"""Open literature retrieval with identity, date and full-text checks."""
import datetime as dt
import difflib
import hashlib
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote

import requests

EUROPE = 'https://www.ebi.ac.uk/europepmc/webservices/rest/'
TOPICS = {
    '训练营养': '(TITLE_ABS:"resistance training" OR TITLE_ABS:"exercise recovery") AND (TITLE_ABS:nutrition OR TITLE_ABS:supplementation)',
    '日常饮食': '(TITLE_ABS:"dietary intervention" OR TITLE_ABS:"fruit intake" OR TITLE_ABS:"vegetable intake" OR TITLE_ABS:"diet quality")',
    '补充剂': '(TITLE_ABS:"dietary supplement" OR TITLE_ABS:"nutritional supplement")',
    '体重与代谢': '(TITLE_ABS:"weight management" OR TITLE_ABS:"metabolic health" OR TITLE_ABS:"dietary intake")',
}


def clean_doi(value):
    return re.sub(r'^https?://(?:dx\.)?doi.org/', '', str(value or '').strip(), flags=re.I).lower().rstrip('.,;')


def words(text):
    return set(re.findall(r'[a-z0-9]+', str(text).lower()))


def compatible(a,b):
    a,b=words(a),words(b)
    return bool(a and b and len(a & b)/min(len(a),len(b))>=0.8)


def parse_json(text):
    import json
    return json.loads(re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip()))


def cached_fulltext(paper,path,verification):
    """Recover only the exact previously verified JATS; never a synopsis."""
    data=path.read_bytes()
    if not verification.get('sha256') or hashlib.sha256(data).hexdigest()!=verification['sha256']:
        raise ValueError('缓存全文校验值不匹配，未恢复')
    if verification.get('doi')!=paper['doi'] or verification.get('pmid')!=paper['pmid']:
        raise ValueError('缓存核验记录与论文身份不匹配')
    try:root=ET.fromstring(data)
    except ET.ParseError:raise ValueError('缓存全文 XML 无效') from None
    ids={x.get('pub-id-type'):''.join(x.itertext()).strip() for x in root.findall('./front/article-meta/article-id')}
    title=root.find('./front/article-meta/title-group/article-title')
    if root.tag!='article' or title is None or clean_doi(ids.get('doi'))!=paper['doi'] or ids.get('pmid')!=paper['pmid'] or not compatible(''.join(title.itertext()),paper['title']):
        raise ValueError('缓存全文与原论文不匹配')
    if root.get('article-type') in ('retraction','withdrawal','abstract','correction'):raise ValueError('缓存不是可用研究全文')
    body=root.find('body')
    if body is None:raise ValueError('缓存缺少全文正文')
    sections=[];abstract=root.find('./front/article-meta/abstract')
    if abstract is not None:sections.append('[摘要]\n'+''.join(abstract.itertext()))
    for child in body:
        text=' '.join(t.strip() for t in child.itertext() if t.strip())
        if text:sections.append(text)
    text='\n\n'.join(sections)
    if not 4000<=len(text)<=220000 or len(text)!=verification.get('chars'):raise ValueError('缓存全文覆盖与核验记录不一致')
    return {'xml':data.decode('utf-8'),'text':text,'verification':verification}


class Literature:
    def __init__(self):
        self.session=requests.Session();self.session.trust_env=False
        self.session.headers['User-Agent']='Yuejian-Nutrition/1.0 (personal open-access literature reader)'

    def get(self,url,params=None,xml=False):
        try:
            with self.session.get(url,params=params,timeout=(15,90),stream=True) as response:
                response.raise_for_status();chunks=[];size=0
                for chunk in response.iter_content(65536):
                    size+=len(chunk)
                    if size>12*1024*1024:raise ValueError('文献响应超过12 MB，暂不自动处理')
                    chunks.append(chunk)
                body=b''.join(chunks)
            if xml:
                if b'<!ENTITY' in body:raise ValueError('文献 XML 含不支持的实体定义')
                return body
            return requests.models.complexjson.loads(body)
        except requests.RequestException:
            raise ValueError('开放文献接口暂时不可用，未将摘要当作全文') from None

    def search(self,topic,day):
        # MED entries are PubMed-indexed. Only open full text; no gated scraping.
        start=day.replace(year=day.year-5).isoformat() if not (day.month==2 and day.day==29) else f'{day.year-5}-02-28'
        query=f'SRC:MED AND OPEN_ACCESS:Y AND FIRST_PDATE:[{start} TO {day.isoformat()}] AND '
        query+='(PUB_TYPE:"meta-analysis" OR PUB_TYPE:"systematic review" OR PUB_TYPE:"randomized controlled trial") AND '+TOPICS[topic]
        d=self.get(EUROPE+'search',{'query':query+' sort_date:y','format':'json','resultType':'core','pageSize':30})
        result=[]
        for x in d.get('resultList',{}).get('result',[]):
            doi=clean_doi(x.get('doi'));pmcid=x.get('pmcid','');pmid=str(x.get('id',''))
            types=x.get('pubTypeList',{}).get('pubType',[])
            if not doi.startswith('10.') or not re.fullmatch(r'PMC\d+',pmcid) or not pmid.isdigit():continue
            if x.get('isOpenAccess')!='Y' or x.get('firstPublicationDate','9999')>day.isoformat():continue
            if any(re.search(r'retract|withdraw',str(t),re.I) for t in types) or re.search(r'retract|withdraw',x.get('title',''),re.I):continue
            if not any(re.search(r'meta-analysis|systematic review|randomized controlled trial',str(t),re.I) for t in types):continue
            result.append({'doi':doi,'pmid':pmid,'pmcid':pmcid,'title':x['title'].rstrip('.'),
                'published':x.get('firstPublicationDate'),'journal':x.get('journalInfo',{}).get('journal',{}).get('title',''),
                'types':types,'abstract':x.get('abstractText',''),'category':topic,
                'url':'https://doi.org/'+doi,'fulltext_url':'https://pmc.ncbi.nlm.nih.gov/articles/'+pmcid+'/'})
        return result

    def fulltext(self,paper):
        data=self.get(EUROPE+paper['pmcid']+'/fullTextXML',xml=True)
        try:root=ET.fromstring(data)
        except ET.ParseError:raise ValueError('开放全文返回的不是有效 XML，未通过核验') from None
        if root.tag!='article':raise ValueError('开放全文不是 JATS article，可能是 HTML 或错误页')
        if root.attrib.get('article-type') in ('retraction','withdrawal','abstract','correction'):raise ValueError('资料已撤回、更正或仅摘要')
        ids={x.get('pub-id-type'):''.join(x.itertext()).strip() for x in root.findall('./front/article-meta/article-id')}
        title=''.join(root.findtext('./front/article-meta/title-group/article-title',''))
        title_node=root.find('./front/article-meta/title-group/article-title')
        if title_node is not None:title=''.join(title_node.itertext())
        if clean_doi(ids.get('doi'))!=paper['doi'] or ids.get('pmid')!=paper['pmid'] or not compatible(title,paper['title']):
            raise ValueError('全文与题录的 DOI、PMID 或标题不匹配')
        body=root.find('body')
        if body is None:raise ValueError('没有论文正文，不使用摘要出刊')
        sections=[]
        abstract=root.find('./front/article-meta/abstract')
        if abstract is not None:sections.append('[摘要]\n'+''.join(abstract.itertext()))
        # Include tables and captions in document order, not only paragraphs from the abstract.
        for child in body:
            text=' '.join(t.strip() for t in child.itertext() if t.strip())
            if text:sections.append(text)
        text='\n\n'.join(sections)
        if len(text)<4000:raise ValueError('全文文字过短，无法核实方法与结果')
        if len(text)>220000:raise ValueError('全文超过22万字符，未截断冒充全文核验')
        lower=text.lower()
        if not ('method' in lower and ('result' in lower or 'finding' in lower) and ('limitation' in lower or 'discussion' in lower)):
            raise ValueError('全文缺少可识别的方法、结果或讨论，不能自动核验')
        # Independent DOI metadata check; no paid/publisher login access.
        meta=self.get('https://api.crossref.org/works/'+quote(paper['doi'],safe=''))['message']
        if clean_doi(meta.get('DOI'))!=paper['doi'] or not compatible((meta.get('title') or [''])[0],paper['title']):
            raise ValueError('Crossref 题录与主论文不一致')
        return {'xml':data.decode('utf-8',errors='replace'),'text':text,
            'verification':{'doi':paper['doi'],'pmid':paper['pmid'],'pmcid':paper['pmcid'],
                'identity_sources':['Europe PMC/PubMed MED','PMC JATS full text','Crossref'],
                'chars':len(text),'sha256':hashlib.sha256(data).hexdigest(),
                'checked_at':dt.datetime.now(dt.timezone.utc).isoformat(),
                'crossref_online_date':meta.get('published-online',{}).get('date-parts'),
                'crossref_print_date':meta.get('published-print',{}).get('date-parts'),
                'date_note':'正式在线与卷期日期可能不同，引用使用题录日期并保留原始记录'}}
