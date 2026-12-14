import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from archive import CAT, plan, parse

ROOT = Path(__file__).resolve().parents[1]


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(temp.name)
        Path('assets').mkdir()
        for f in [CAT, 'index.html', 'all.html', 'shelves.html', 'jinjiancheng.html',
                  'shengjibobo.html', 'dichanxuanji.html']:
            if (ROOT / f).exists():
                shutil.copyfile(ROOT / f, f)
        self.before = json.loads(Path(CAT).read_text())
        for item in self.before:
            os.symlink(ROOT / item['u'], item['u'])
        # Deliberately omit every old article at the source.
        self.rows = []
        self.source = {}

    def add(self, n, author, date='2098-01-09', link=None, body=None, by=''):
        name = f'feed-{date}-{n}.html'
        self.rows.append(dict(t='Sample '+str(n), d=date, c='feed', u=name))
        body = '可核对的文章正文。'*10 if body is None else body
        link = link or n
        self.source[name] = f'''<h1>Sample {n}</h1>
        <div class="post-meta"><span>{date}</span><span>{author}</span>
        <a href="https://mp.weixin.qq.com/s/sample-{link}">原文</a></div>
        <div class="prose">{by}<p>{body}</p></div>
        <section class="comments"><span>共 1 条</span><p>保留留言</p></section>'''

    def scan(self):
        self.source[CAT] = json.dumps(self.rows)
        return plan(self.source.__getitem__)

    def test_incremental(self):
        self.add(1, '金渐成')
        self.add(2, '金渐成')
        self.add(3, '天机奇谈', date='2023-07-19', by='<p>原创 天玑 生玑伯伯 2023-07-19</p>')
        self.add(4, '金渐成', by='<p>原创 玄机Sir | 地产玄机 | 2098-01-09</p>')
        self.add(5, '天机奇谈', body='金渐成、地产玄机和生玑伯伯均被这篇其他作者的文章提及。')
        self.add(6, '金渐成', link=1)
        self.add(7, '金渐成', body='此内容已删除')
        self.add(8, '金渐成', by='<p>原创 其他作者 2098-01-09</p>')
        changes = self.scan()
        after = json.loads(changes[CAT])
        self.assertEqual(len(after), len(self.before)+4)
        old = {x['u'] for x in self.before}
        self.assertFalse(old.intersection(changes))
        self.assertEqual([x for x in after if x['u'] in old], self.before)
        added = [x for x in after if x['u'] not in old]
        self.assertEqual([x['t'] for x in added], ['Sample 1','Sample 2','Sample 4','Sample 3'])
        for x in added:
            self.assertIn('保留留言', changes[x['u']])
            self.assertIn(x['u'], changes[x['c']+'.html'])
            self.assertIn(x['u'], changes['all.html'])
            self.assertEqual(parse(x, changes[x['u']])[0], x['c'])
        for p, data in changes.items():
            Path(p).write_bytes(data.encode())
        self.assertEqual(self.scan(), {})
        self.rows = self.rows[-1:]
        self.assertEqual(self.scan(), {})

    def test_untrusted_or_broken_source(self):
        with self.assertRaises(ValueError):
            self.scan()
        self.add(1, '金渐成', body='非正常页面'*10+'<script>bad()</script>')
        with self.assertRaises(ValueError):
            self.scan()
        self.rows[0]['u'] = '../evil.html'
        with self.assertRaises(ValueError):
            self.scan()
        self.assertEqual(json.loads(Path(CAT).read_text()), self.before)

    def test_duplicate(self):
        self.rows = self.before[:1]
        self.assertEqual(self.scan(), {})

    def test_comment_backfill(self):
        from archive import COMMENTS, RECORD, merge_comments, refresh_comments
        entry = next(x for x in self.before if x['u']=='jinjiancheng-2026-12-09.html')
        page = Path(entry['u']).read_text()
        block = COMMENTS.search(page)[0]
        rows = RECORD.findall(block)
        author = next(x for x in rows if 'is-author' in x)
        second = author.replace('cmt-text">', 'cmt-text">新的评论')
        upstream = page.replace(rows[0], rows[0] + second + second).replace(rows[-1], '')
        upstream = upstream.replace('赞 234', '赞 900')
        changed, count, total = merge_comments(page, upstream)
        self.assertEqual((count, total), (2, len(rows)+2))
        self.assertIn(rows[-1], changed)
        self.assertEqual(merge_comments(changed, upstream)[1], 0)
        self.assertEqual(merge_comments(changed, '<article></article>')[0], changed)
        self.assertEqual(changed.partition('<section class="comments')[0],
                         page.partition('<section class="comments')[0])
        empty = page.replace(block, '<section class="comments comments-empty"></section>')
        self.assertEqual(merge_comments(empty, page)[1], len(rows))
        changes = {}
        src = {CAT:json.dumps([entry]), entry['u']:upstream}
        self.assertEqual(refresh_comments(src.__getitem__, changes), 2)
        self.assertEqual(refresh_comments(src.__getitem__, changes), 0)
        for index in ['all.html', 'jinjiancheng.html']:
            self.assertIn(f'{total} 留言', changes[index].split(entry['u'],1)[1].split('</a>',1)[0])

    def test_nested_and_legacy(self):
        from archive import COMMENTS, RECORD, merge_comments, embedded_comments
        page = Path('jinjiancheng-2026-09-29.html').read_text()
        block = COMMENTS.search(page)[0]
        self.assertEqual(len(RECORD.findall(block)), block.count('class="cmt-main"'))
        empty = page.replace(block, '<section class="comments comments-empty"></section>')
        merged, count, total = merge_comments(empty, page)
        self.assertEqual(count, block.count('class="cmt-main"'))
        self.assertEqual(merge_comments(merged, page)[1], 0)
        page = Path('jinjiancheng-2025-05-03.html').read_text()
        self.assertTrue(embedded_comments(page))
        newer = page.replace('<h3>评论区</h3>', '<h3>评论区</h3><h4>新读者</h4><p>补录</p>')
        merged, count, _ = merge_comments(page, newer)
        self.assertEqual(count, 1)
        self.assertEqual(merge_comments(merged, newer)[1], 0)
