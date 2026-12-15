"""Security and failure cases. No external resources, player or card."""
import unittest
from yurituner import bml


class StaticPage(unittest.TestCase):
    def test_denied(self):
        for xml in (b'<!DOCTYPE bml [<!ENTITY a SYSTEM "file:///secret">]><bml><body>&a;</body></bml>',
                    b'<!DOCTYPE bml SYSTEM "https://example.invalid"><bml><body/></bml>',
                    b'<bml><body>\x00</body></bml>',b'a'*262145):
            with self.assertRaises(ValueError):
                bml.document(xml)

    def test_draw_only(self):
        root=bml.document(b'''<bml><head><script>remote()</script></head>
         <body onload="remote()"><object data="https://example.invalid"/>
         <object data="../secret"/><script><p>bad</p></script>
         <p style="left:12px; color-index:999; background:url(file:///x)">OK</p>
         <p style="visibility:hidden">hidden</p></body></bml>''')
        ops=bml.page(root,{},[],{})
        self.assertEqual(ops,[dict(x=12,y=0,w=960,h=48,text="OK",rgb=(255,255,255),size=20)])

    def test_truncated(self):
        for bad in (b"\0", b"\0\xff"+"2".encode()*22, b"\0\x16"+b"1"*22):
            self.assertEqual(bml.news_rows(bad),[])
        self.assertFalse(bml.image(b'<svg onload="bad()"/>',bml.colors(b'')))
        self.assertEqual(list(bml.parts(b'Content-Type: multipart/mixed; boundary="a"\r\n\r\n'
                    b'--a\r\nContent-Location: ../../path\r\nContent-Length: 1\r\n\r\nx\r\n--a--')),[])


if __name__ == "__main__":
    unittest.main()
