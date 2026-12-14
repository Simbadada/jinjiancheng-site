"""Append articles from one pinned upstream snapshot. Python 3.10+, no secrets."""
import datetime as dt
import html
import json
from html.parser import HTMLParser
from pathlib import Path
import re
import subprocess
import tempfile

UPSTREAM = 'mingyuezhixin-glitch/jinjiancheng-site'
CAT = 'assets/articles.json'
NAMES = {'jinjiancheng': '金渐成', 'shengjibobo': '生玑伯伯', 'dichanxuanji': '地产玄机'}
AUTHORS = {v: k for k, v in NAMES.items()}
AUTHORS['玄机Sir'] = 'dichanxuanji'
ROW = re.compile(r'<a class="row" data-ch="[^"]+" href="([^"]+)">.*?</a>', re.S)
URL = re.compile(r'[\w-]+-(\d{4}-\d\d-\d\d)(?:-\d+)?\.html', re.ASCII)
esc = html.escape


def text(fragment):
    return html.unescape(re.sub('<[^>]*>', '', fragment)).strip()


def section(src, marker, end):
    _, found, tail = src.partition(marker)
    result, closed, _ = tail.partition(end)
    if not found or not closed:
        raise ValueError('Missing expected markup: ' + marker)
    return result


def original_link(page):
    header = page.partition('<div class="prose">')[0]
    m = re.search(r'href="(https://mp\.weixin\.qq\.com/s(?:/|\?)[^"]+)"', header)
    return html.unescape(m[1]).split('#')[0] if m else ''


class SafeHTML(HTMLParser):
    """Keep the original prose and comment markup, never upstream site scripts."""
    tags = set('p strong b h2 h3 h4 span div details summary em i blockquote ul ol li br a img code pre'.split())

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.tags:
            raise ValueError('Unrecognized article tag: ' + tag)
        attrs = dict(attrs)
        a = ''
        if tag == 'img':
            src = (attrs.get('src') or '').replace('http://', 'https://', 1)
            if not re.fullmatch(r'https://(?:res\.wx\.qq\.com|mmbiz\.qpic\.cn)/[^"\s]+', src):
                raise ValueError('Unrecognized image host')
            a = f' src="{esc(src)}" loading="lazy" referrerpolicy="no-referrer"'
        elif tag == 'a':
            href = attrs.get('href') or ''
            if href.startswith('https://'):
                a = f' href="{esc(href)}" rel="noreferrer noopener"'
        elif attrs.get('class'):
            a = ' class="' + esc(attrs['class']) + '"'
        self.parts.append('<' + tag + a + '>')

    def handle_endtag(self, tag):
        if tag in self.tags and tag not in ('img', 'br'):
            self.parts.append('</' + tag + '>')

    def handle_data(self, data):
        self.parts.append(esc(data, quote=False))


def clean(fragment):
    safe = SafeHTML()
    safe.feed(fragment)
    safe.close()
    return ''.join(safe.parts)


def parse(row, page):
    meta = section(page, '<div class="post-meta">', '</div>')
    body = section(page, '<div class="prose">', '</div>')
    spans = [text(s) for s in re.findall(r'<span>(.*?)</span>', meta)]
    byline = re.match(r'\s*<p>原创\s+([^<]{1,120})</p>', body)
    if byline:
        fields = re.split(r'[\s|｜]+', text(byline[1]).split('20')[0])
    else:
        fields = spans[1:2]
    authors = {AUTHORS[f] for f in fields if f in AUTHORS}
    if len(authors) != 1:
        return None
    channel = authors.pop()
    if spans[0] != row['d'] or text(section(page, '<h1>', '</h1>')) != row['t'].strip():
        raise ValueError('Article and index disagree: ' + row['u'])
    prose = text(body[byline.end():] if byline else body)
    if len(prose) < 20 or re.search(r'^(?:此内容已|该文章已|内容已被|本文已删除|此文章已|已撤稿|暂无正文|此账号已)', prose):
        return None
    comments = ''
    count = 0
    if '<section class="comments' in page:
        fragment = section(page, '<section class="comments', '</section>')
        fragment = fragment.split('>', 1)[1]
        m = re.search(r'共\s*(\d+)\s*条', fragment)
        count = int(m[1]) if m else 0
        comments = '<section class="comments">' + clean(fragment) + '</section>'
    if byline and NAMES[channel] not in byline[1]:
        body = body[byline.end():]  # Use the canonical name in the post metadata.
    return channel, clean(body), comments, count


def page_for(template, entry, body, comments, link):
    name, title = NAMES[entry['c']], esc(entry['t'])
    prefix = template.split('<main>')[0]
    prefix = re.sub('<title>.*?</title>', lambda _: f'<title>{title} · {name}</title>', prefix)
    source = f'<a href="{esc(link)}" rel="noreferrer">原文链接</a>' if link else ''
    return prefix + f'''<main><div class="container"><article class="post-wrap">
<div class="post-head"><a href="all.html">馆藏检索</a> / <a href="{entry['c']}.html">{name}</a>
<h1>{title}</h1>
<div class="post-meta"><span>{entry['d']}</span><span>{name}</span>{source}</div></div>
<div class="prose">{body}</div>
{comments}
</article></div></main></body></html>'''


def replace(s, pattern, value):
    matches = list(re.finditer(pattern, s))
    if len(matches) != 1:
        raise ValueError('Unexpected local index format: ' + pattern)
    a, b = matches[0].span(1)
    return s[:a] + str(value) + s[b:]


def bump(s, pattern, n):
    return replace(s, pattern, int(re.search(pattern, s)[1]) + n)


def render(entries, old_rows, counts, grouped):
    out = []
    year = None
    for x in entries:
        c, u, d = x['c'], x['u'], x['d']
        if grouped and year != d[:4]:
            if year:
                out.append('</div>')
            year = d[:4]
            total = sum(e['d'].startswith(year) for e in entries)
            out.append(f'<div class="year-head"><span class="y">{year}</span><span class="n">{total} 篇</span><span class="line"></span></div><div class="rows">')
        if u in old_rows:
            out.append(old_rows[u])
        else:
            n = counts[u]
            badge = f'<span class="tag tag-cmt">{n} 留言</span>' if n else ''
            out.append(f'<a class="row" data-ch="{c}" href="{u}"><span class="date">{d}</span><span class="title">{esc(x["t"])}</span><span class="tags"><span class="tag">{NAMES[c]}</span>{badge}</span></a>')
    if grouped:
        out.append('</div>')
    return ''.join(out)


def update_list(s, entries, counts, grouped):
    start = '<div id="list">' if grouped else '<div class="rows" id="list">'
    end = '</div><div class="empty-note"'
    fragment = section(s, start, end)
    old = {m[1]: m[0] for m in ROW.finditer(fragment)}
    if sorted(old) != sorted(e['u'] for e in entries if e['u'] not in counts):
        raise ValueError('Index mismatch; refusing to drop old article links')
    s = s.replace(start + fragment + end, start + render(entries, old, counts, grouped) + end)
    if grouped:
        s = replace(s, r'<b>(\d+)</b><span>篇文章', len(entries))
        s = replace(s, r'<b>(\d+)</b><span>个年份', len({e['d'][:4] for e in entries}))
        s = replace(s, r'<b>([^<>]+)</b><span>时间跨度', entries[-1]['d']+' ~ '+entries[0]['d'])
    else:
        s = replace(s, r'书架共 <strong>(\d+)</strong>', len(entries))
    if [m[1] for m in ROW.finditer(s)] != [e['u'] for e in entries]:
        raise ValueError('Failed index verification')
    return s


def indexes(read, entries, counts, channels):
    home, shelves, catalog = map(read, ('index.html', 'shelves.html', 'all.html'))
    home = bump(home, r'<b>(\d+)</b><span>篇文章', len(counts))
    home = bump(home, r'<b>(\d+)</b><span>条读者留言', sum(counts.values()))
    files = {}
    for c in sorted(channels):
        name = NAMES[c]
        items = [x for x in entries if x['c'] == c]
        comments = sum(counts.get(x['u'], 0) for x in items)
        newest = items[0]
        latest = f'<a href="{newest["u"]}">{esc(newest["t"])}</a>'
        if f'data-ch="{c}"' not in catalog:
            # First article on a previously absent shelf.
            if c != 'dichanxuanji' or Path(c+'.html').exists():
                raise ValueError('Unexpected missing category')
            template = read('shengjibobo.html')
            body = section(template, '<div id="list">', '</div><div class="empty-note"')
            shelf = template.replace(body, '').replace('生玑伯伯', name).replace('shengjibobo', c)
            shelf = replace(shelf, r'<p class="lead">([^<]+)</p>', '房地产行业观察与市场随笔。')
            catalog = bump(catalog, r'全馆 (\d+) 个书架', 1)
            catalog = catalog.replace('</div><div class="rows" id="list">', f'<span class="chip" data-ch="{c}">{name}</span></div><div class="rows" id="list">')
            shelves = bump(shelves, r'馆内共 (\d+) 座书架', 1)
            home = bump(home, r'<b>(\d+)</b><span>个公众号', 1).replace('馆藏四个公众号', '馆藏五个公众号')
            grid = '<div class="shelf-grid">'
            home = home.replace(grid, grid+f'<a class="shelf" href="{c}.html"><div class="shelf-head"><b>{name}</b><span>0 篇</span></div><p>房地产行业观察与市场随笔。</p></a>', 1)
            shelves = shelves.replace(grid, grid+f'<div class="shelf"><a class="shelf-head" href="{c}.html"><b>{name}</b><span>0 篇 · 0 条留言</span></a><p>房地产行业观察与市场随笔。</p><div class="shelf-foot">最近上架 {latest}</div></div>', 1)
        else:
            shelf = read(c+'.html')
        files[c+'.html'] = update_list(shelf, items, counts, True)
        home = replace(home, f'<b>{name}</b><span>([0-9]+) 篇', len(items))
        shelves = replace(shelves, f'<b>{name}</b><span>([0-9]+) 篇', len(items))
        shelves = bump(shelves, f'<b>{name}</b><span>[0-9]+ 篇 · ([0-9]+) 条留言', comments)
        shelves = replace(shelves, f'<b>{name}</b>.*?最近上架 (<a [^>]+>[^<]*</a>)', latest)
    files.update({'index.html':home, 'shelves.html':shelves,
                  'all.html':update_list(catalog, entries, counts, False),
                  CAT:json.dumps(entries, ensure_ascii=False, separators=(',', ':'))})
    return files


def plan(remote):
    def read(path):
        return Path(path).read_bytes().decode('utf-8')

    local = json.loads(read(CAT))
    upstream = json.loads(remote(CAT))
    if not local or not isinstance(upstream, list) or not upstream:
        raise ValueError('Empty catalog')
    urls = {x['u']: x for x in local}
    keys = {(x['d'], x['t'].strip()) for x in local}
    if len(urls) != len(local):
        raise ValueError('Duplicate paths in local catalog')
    additions, counts, channels = {}, {}, set()
    links = None
    template = read('all.html')
    for row in upstream:
        u, title, date = row['u'], row['t'].strip(), row['d']
        m = URL.fullmatch(u)
        if not m or m[1] != date or not title or dt.date.fromisoformat(date).isoformat() != date:
            raise ValueError('Invalid upstream catalog entry')
        if (date, title) in keys:
            continue
        page = remote(u)
        result = parse(row, page)
        if not result:
            continue
        c, body, comments, count = result
        link = original_link(page)
        if links is None:
            links = {original_link(read(x)) for x in urls if URL.fullmatch(x)}
        if link and link in links:
            continue
        # Preserve every existing file even when a publisher recycles a date.
        name = u if u.startswith(c+'-') else f'{c}-{date}.html'
        suffix = 2
        while name in urls or name in additions or Path(name).exists():
            name = f'{c}-{date}-{suffix}.html'
            suffix += 1
        item = dict(t=title, d=date, c=c, u=name)
        additions[name] = page_for(template, item, body, comments, link)
        keys.add((date, title))
        links.add(link)
        channels.add(c)
        counts[name] = count
        local.append(item)
    if not additions:
        return {}
    local.sort(key=lambda x:x['d'], reverse=True)
    return {**additions, **indexes(read, local, counts, channels)}


COMMENTS = re.compile(r'<section class="comments(?: [^"]*)?">.*?</section>', re.S)
RECORD = re.compile(r'<div class="cmt(?: [^"]*)?">.*?<div class="cmt-text">.*?</div>\s*</div>(?:\s*</div>)?', re.S)


def comment_ids(rows):
    """Match repeated replies by occurrence, ignoring order, region and like count."""
    seen = {}
    for r in rows:
        name = re.search(r'<span class="cmt-name[^"]*">(.*?)</span>', r, re.S)
        message = section(r, '<div class="cmt-text">', '</div>')
        key = (text(name[1]) if name else '', 'is-author' in r.split('>')[0],
               ' '.join(text(message).split()), tuple(re.findall(r'<img [^>]*src="(?:https?:)?([^"]+)"', message)))
        seen[key] = seen.get(key, 0) + 1
        yield key, seen[key]


def embedded_comments(source):
    """Older exports sometimes put the discussion at the end of div.prose."""
    part = re.search(r'<h3>(?:留言区|评论区)</h3>(.*?)</div>', source, re.S)
    if not part:
        return []
    result = []
    for name, body in re.findall(r'<h[34]>([^\n]*?)</h[34]>(.*?)(?=<h[34]>|$)', part[1], re.S):
        likes = re.match(r'\s*<p>(赞\s*\d+)</p>', body)
        badge = ''
        if likes:
            badge = f'<span class="cmt-like">{likes[1]}</span>'
            body = body[likes.end():]
        if not text(body):
            continue
        author = ' is-author' if text(name) in ('作者', '金渐成 作者') else ''
        result.append(f'<div class="cmt{author}"><div class="cmt-main"><div class="cmt-head">'
                      f'<span class="cmt-name">{esc(text(name))}</span>{badge}</div>'
                      f'<div class="cmt-text">{body}</div></div></div>')
    return result


def merge_comments(page, source):
    old, incoming = COMMENTS.search(page), COMMENTS.search(source)
    if not incoming or (old and old[0] == incoming[0] and not embedded_comments(source)):
        return page, 0, 0
    previous = RECORD.findall(old[0]) if old else []
    fresh = RECORD.findall(incoming[0])
    if len(fresh) != incoming[0].count('class="cmt-main"') or (
            old and len(previous) != old[0].count('class="cmt-main"')):
        raise ValueError('Unknown comment layout')
    # Treat nested author replies as separate records without altering saved markup.
    fresh = [r + '</div>' if not re.search(r'</div>\s*</div>\s*</div>$', r) else r for r in fresh]
    saved = dict(zip(comment_ids(previous), previous))
    legacy = set(comment_ids(embedded_comments(page)))
    existing = set(comment_ids(fresh))
    fresh += [r for k,r in zip(comment_ids(embedded_comments(source)), embedded_comments(source))
              if k not in existing]
    # Insert after the nearest surviving predecessor. Never remove or edit old rows.
    at = None
    new = {}
    for key, record in zip(comment_ids(fresh), fresh):
        if key in saved:
            at = key
        elif key not in legacy:
            new.setdefault(at, []).append(clean(record))
    delta = sum(map(len, new.values()))
    if not delta:
        return page, 0, 0
    total = len(saved) + delta
    if previous:
        merged = old[0]
        ids = iter(saved)
        def insert(m):
            return m[0] + ''.join(new.get(next(ids), []))
        merged = RECORD.sub(insert, merged)
        marker = '<div class="cmt-list">'
        if marker not in merged:
            raise ValueError('Missing comment list')
        merged = merged.replace(marker, marker + ''.join(new.get(None, [])), 1)
        merged = re.sub(r'共\s*\d+\s*条(?: · 累计 [^<]+)?', f'共 {total} 条', merged, count=1)
    else:
        merged = (f'<section class="comments"><div class="comments-head"><h2>读者留言</h2>'
                  f'<span>共 {total} 条</span></div><div class="cmt-list">' +
                  ''.join(new[None]) + '</div></section>')
    if len(RECORD.findall(merged)) != total:
        raise ValueError('Comment verification failed')
    if old:
        page = page[:old.start()] + merged + page[old.end():]
    else:
        if '</article>' not in page:
            raise ValueError('Missing article')
        page = page.replace('</article>', merged + '</article>', 1)
    return page, delta, total


def refresh_comments(remote, changes):
    def read(name):
        return changes[name] if name in changes else Path(name).read_bytes().decode('utf8')

    sources = json.loads(remote(CAT))
    local = json.loads(read(CAT))
    by_title = {}
    for entry in local:
        if entry['c'] in NAMES and URL.fullmatch(entry['u']):
            by_title.setdefault((entry['d'], entry['t'].strip()), []).append(entry)
    counts, increments = {}, {}
    for row in sources:
        matches = by_title.get((row['d'], row['t'].strip()), [])
        if not matches:
            continue
        entry = next((x for x in matches if x['u'] == row['u']), matches[0])
        name, channel = entry['u'], entry['c']
        page, source = read(name), remote(row['u'])
        first, second = original_link(page), original_link(source)
        if first and second and first != second:
            continue
        page, delta, total = merge_comments(page, source)
        if delta:
            changes[name] = page
            counts[name] = total
            increments[channel] = increments.get(channel, 0) + delta
    if not counts:
        return 0

    def update_badge(match):
        if match[1] not in counts:
            return match[0]
        badge = f'<span class="tag tag-cmt">{counts[match[1]]} 留言</span>'
        row = re.sub(r'<span class="tag tag-cmt">.*?</span>', '', match[0])
        return row.replace('</span></a>', badge+'</span></a>')

    for key in ['all', *increments]:
        name = key + '.html'
        changes[name] = ROW.sub(update_badge, read(name))
    shelves = read('shelves.html')
    for c, n in increments.items():
        shelves = bump(shelves, f'<b>{NAMES[c]}</b><span>[0-9]+ 篇 · ([0-9]+) 条留言', n)
    changes['shelves.html'] = shelves
    total = sum(increments.values())
    changes['index.html'] = bump(read('index.html'), r'<b>(\d+)</b><span>条读者留言', total)
    return total


def sync(source):
    def remote(path):
        p = source / path
        if p.is_symlink() or not p.resolve().is_relative_to(source.resolve()) or p.stat().st_size > 8_000_000:
            raise ValueError('Unexpected upstream file')
        return p.read_bytes().decode('utf-8-sig')

    changes = plan(remote)
    added = {name for name in changes if URL.fullmatch(name)}
    extra = refresh_comments(remote, changes)
    for name, content in changes.items():
        path = Path(name)
        if path.is_symlink():
            raise ValueError('Unexpected symbolic link')
        with path.open('xb' if name in added else 'wb') as stream:
            stream.write(content.encode('utf-8'))
    print('New articles:', len(added))
    print('Additional comments on archived articles:', extra)


def main():
    # One shallow snapshot avoids a separate network request for every article.
    with tempfile.TemporaryDirectory() as temp:
        subprocess.run(['git', 'clone', '-q', '--depth=1', '--branch=main', '--no-tags',
                        f'https://github.com/{UPSTREAM}.git', temp], check=True)
        print('Source:', subprocess.check_output(['git','-C',temp,'rev-parse','HEAD'],text=True).strip())
        sync(Path(temp))


if __name__ == '__main__':
    main()
