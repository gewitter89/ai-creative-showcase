import sys
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
import os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from serve_storefront import create_server

class PublicTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name) / 'repo'
        self.root.mkdir()
        self.private = Path(t.name) / 'private'
        self.private.mkdir()
        self.secret = self.private / 'secret'
        self.secret.write_bytes(b'private-fixture')
        self.preview = self.root / 'assets/newyear/ny-kyiv-01/preview.webp'
        self.preview.parent.mkdir(parents=True)
        self.preview.write_bytes(b'RIFF\x00\x00\x00\x00WEBPfixture')
        (self.root / 'index.html').write_text('hello')
        self.srv = create_server(self.root, port=0)
        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={'poll_interval':0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
    def close(self):
        self.srv.shutdown(); self.srv.server_close(); self.thread.join(2)
    def get(self,path,method='GET'):
        url = 'http://127.0.0.1:%d%s' % (self.srv.server_address[1],path)
        try:
            with urllib.request.urlopen(urllib.request.Request(url,method=method),timeout=2) as r:
                return r.status,r.read()
        except urllib.error.HTTPError as e:
            return e.code,e.read()
    def test_normal(self):
        self.assertEqual(self.get('/'),(200,b'hello'))
        self.assertEqual(self.get('/studio/'),(200,b'hello'))
        self.assertEqual(self.get('/assets/newyear/ny-kyiv-01/preview.webp')[0],200)
        self.assertEqual(self.get('/','HEAD'),(200,b''))
    def test_assets_symlink(self):
        (self.root/'assets').rename(self.root/'old')
        target=self.private/'newyear/ny-kyiv-01';target.mkdir(parents=True)
        (target/'preview.webp').write_bytes(b'private-fixture')
        (self.root/'assets').symlink_to(self.private,target_is_directory=True)
        self.assertEqual(self.get('/assets/newyear/ny-kyiv-01/preview.webp')[0],404)
    def test_static_symlink_inside_repo(self):
        (self.root/'secret.txt').write_bytes(b'private-fixture')
        (self.root/'catalog.json').symlink_to(self.root/'secret.txt')
        self.assertEqual(self.get('/catalog.json')[0],404)
    def test_preview_symlink_inside_assets(self):
        s=self.preview.parent/'private.txt';s.write_bytes(b'private-fixture')
        self.preview.unlink();self.preview.symlink_to(s)
        self.assertEqual(self.get('/assets/newyear/ny-kyiv-01/preview.webp')[0],404)
    def test_hardlink(self):
        self.preview.unlink();os.link(self.secret,self.preview)
        self.assertEqual(self.get('/assets/newyear/ny-kyiv-01/preview.webp')[0],404)
    def test_large_static(self):
        (self.root/'catalog.json').write_bytes(b'x'*(1024*1024+1))
        self.assertEqual(self.get('/catalog.json')[0],404)
    def test_large_preview(self):
        self.preview.write_bytes(b'x'*(4*1024*1024+1))
        self.assertEqual(self.get('/assets/newyear/ny-kyiv-01/preview.webp')[0],404)
    def test_fifo(self):
        self.preview.unlink();os.mkfifo(self.preview)
        self.assertEqual(self.get('/assets/newyear/ny-kyiv-01/preview.webp')[0],404)
    def test_traversal(self):
        for p in ['/.git/HEAD','/assets/newyear/ny-kyiv-01/%2e%2e/private.txt','/generation_manifest.json','/studio/%2e%2e/secret']:
            self.assertEqual(self.get(p)[0],404)
    def test_missing(self):
        self.preview.unlink()
        self.assertEqual(self.get('/assets/newyear/ny-kyiv-01/preview.webp')[0],404)
if __name__=='__main__': unittest.main()
