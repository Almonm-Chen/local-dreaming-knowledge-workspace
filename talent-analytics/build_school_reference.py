"""Fetch official historical MOE lists and bind verified QS 2027 results."""
from html.parser import HTMLParser
from urllib.request import urlopen, Request
from datetime import datetime, timezone
from pathlib import Path
import hashlib,json,sqlite3

ROOT=Path(__file__).resolve().parent
URLS={'985':'https://www.moe.gov.cn/srcsite/A22/s7065/200612/t20061206_128833.html','211':'https://www.moe.gov.cn/srcsite/A22/s7065/200512/t20051223_82762.html'}
QS_URL='https://www.topuniversities.com/where-to-study/asia/china/guide'
QS={'机构572c984':296,'机构ae67268':443,'机构0a5deb6':452,'机构a711957':463}

class Cells(HTMLParser):
    def __init__(self): super().__init__();self.in_cell=False;self.buf='';self.cells=[]
    def handle_starttag(self,tag,attrs):
        if tag=='td': self.in_cell=True;self.buf=''
    def handle_data(self,data):
        if self.in_cell:self.buf+=data
    def handle_endtag(self,tag):
        if tag=='td' and self.in_cell:self.cells.append(''.join(self.buf.split()));self.in_cell=False

def main():
    src=ROOT/'school-sources';src.mkdir(exist_ok=True); lists={}; sources={}
    for kind,url in URLS.items():
        with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=30) as response: raw=response.read()
        parser=Cells();parser.feed(raw.decode('utf-8')); marker=next(i for i,x in enumerate(parser.cells) if x.startswith('经') and '学校名单' in x)
        cells=parser.cells[marker+1:]; lists[kind]=set(cells)
        path=src/('教育部_'+kind+'.html');path.write_bytes(raw)
        sources[kind]={'url':url,'sha256':hashlib.sha256(raw).hexdigest(),'snapshot':str(path),'note':'历史工程名单原文，未列出不推断为否'}
    db=sqlite3.connect(f'file:{(ROOT/"analytics.sqlite").as_posix()}?mode=ro',uri=True)
    schools=[r[0] for r in db.execute("select distinct organization from experiences where kind='教育' and organization is not null and trim(organization)<>'' order by organization")]
    result=[]
    for school in schools:
        result.append({'school':school,'985':'yes' if school in lists['985'] else 'unknown','211':'yes' if school in lists['211'] else 'unknown','qs2027_rank':QS.get(school),'qs2027_source':QS_URL if school in QS else None})
    data={'createdAt':datetime.now(timezone.utc).isoformat(),'sources':sources,'qs':{'year':2027,'type':'世界大学综合排名','source':QS_URL,'note':'仅记录已核实的前500名，未核查不代表未上榜'},'schools':result}
    (ROOT/'school-reference.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({'schools':len(schools),'985_verified':sum(x['985']=='yes' for x in result),'211_verified':sum(x['211']=='yes' for x in result),'qs_verified':sum(x['qs2027_rank'] is not None for x in result)},ensure_ascii=False))

if __name__=='__main__':main()
