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
