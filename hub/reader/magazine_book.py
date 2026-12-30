"""Validated EPUB for a single authorized, proofread magazine article."""
from html import escape
import datetime as dt
import re
import uuid
import zipfile
import xml.etree.ElementTree as ET

def epub(path,article,summary,body):
    title=article['title'];uid='urn:uuid:'+str(uuid.uuid4())
    stamp=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    def paragraphs(text):return ''.join('<p>'+escape(x)+'</p>' for x in text.splitlines() if x.strip())
    sections=[];expected=[];toc=[('summary','AI 总结')]
    for pid,line in enumerate((x for x in body.split('\n') if x.strip()),1):
        heading=re.match(r'^(#{1,3})\s+(.+)$',line)
        value=heading[2] if heading else line
        tag='h'+str(min(len(heading[1])+1,4)) if heading else 'p'
        anchor='p'+str(pid);expected.append(value)
        sections.append('<'+tag+' id="'+anchor+'">'+escape(value)+'</'+tag+'>')
        if heading:toc.append((anchor,value))
    if len(toc)==1:toc.append(('original',title))
    front='<h1>'+escape(title)+'</h1><p>'+escape(article.get('source',''))+'</p><h2 id="summary">AI 总结</h2>'+paragraphs(summary)
    note='<p>以下为原刊文字层的全文保守精校版。AI 逐段审阅，非权威版本对校；保留无法确定的疑点。图片及图表不包含在文字层中。</p>'
    content=front+note+'<section id="original">'+''.join(sections)+'</section>'
    book='<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>'+escape(title)+'</title></head><body>'+content+'</body></html>'
    links=''.join('<li><a href="book.xhtml#'+anchor+'">'+escape(label)+'</a></li>' for anchor,label in toc)
    nav='<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>目录</title></head><body><nav epub:type="toc"><ol>'+links+'</ol></nav></body></html>'
    ncx='<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head><meta name="dtb:uid" content="'+uid+'"/></head><docTitle><text>'+escape(title)+'</text></docTitle><navMap>'+''.join('<navPoint id="n'+str(i)+'" playOrder="'+str(i)+'"><navLabel><text>'+escape(label)+'</text></navLabel><content src="book.xhtml#'+anchor+'"/></navPoint>' for i,(anchor,label) in enumerate(toc,1))+'</navMap></ncx>'
    opf='<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">'+uid+'</dc:identifier><dc:title>'+escape(title)+'</dc:title><dc:language>zh-CN</dc:language><meta property="dcterms:modified">'+stamp+'</meta></metadata><manifest><item id="book" href="book.xhtml" media-type="application/xhtml+xml"/><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/></manifest><spine toc="ncx"><itemref idref="book"/></spine></package>'
    tmp=path.with_suffix('.tmp')
    with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('mimetype','application/epub+zip',compress_type=zipfile.ZIP_STORED)
        z.writestr('META-INF/container.xml','<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        for name,value in [('book.xhtml',book),('nav.xhtml',nav),('toc.ncx',ncx),('content.opf',opf)]:z.writestr('OEBPS/'+name,value)
    with zipfile.ZipFile(tmp) as z:
        if z.testzip() or z.read('mimetype')!=b'application/epub+zip':raise ValueError('EPUB ZIP 校验失败')
        for name in z.namelist():
            if name.endswith(('.xml','.xhtml','.opf','.ncx')):ET.fromstring(z.read(name))
        tree=ET.fromstring(z.read('OEBPS/book.xhtml'))
        original=tree.find('.//{http://www.w3.org/1999/xhtml}section[@id="original"]')
        if [''.join(e.itertext()) for e in original]!=expected:raise ValueError('EPUB 原文读回不一致')
        anchors={e.get('id') for e in tree.iter() if e.get('id')}
        for name,attr in [('nav.xhtml','href'),('toc.ncx','src')]:
            for e in ET.fromstring(z.read('OEBPS/'+name)).iter():
                target=e.get(attr)
                if target and (not target.startswith('book.xhtml#') or target.split('#')[1] not in anchors):raise ValueError('EPUB 目录目标无效')
    tmp.chmod(0o600);tmp.replace(path)
