"""Switch Obsidian's graph between the person overview and all details."""
import argparse,json,pathlib,shutil
from datetime import datetime

ROOT=pathlib.Path(__file__).resolve().parent
GRAPH=ROOT/'vault'/'.obsidian'/'graph.json'
MAIN='(path:"生成_候选人" OR path:"生成_机构" OR path:"生成_岗位") -tag:#图谱/公司主体'

def main():
    parser=argparse.ArgumentParser();parser.add_argument('view',choices=['main','detail']);args=parser.parse_args()
    config=json.loads(GRAPH.read_text(encoding='utf-8-sig'))
    backup=ROOT/'backups'/('graph-view-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.json');backup.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(GRAPH,backup)
    config['search']=MAIN if args.view=='main' else ''
    config['showTags']=False
    groups=config.setdefault('colorGroups',[])
    if not any(x.get('query')=='tag:#图谱/岗位' for x in groups):groups.append({'query':'tag:#图谱/岗位','color':{'a':1,'rgb':0xDB4437}})
    GRAPH.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print('图谱配置已保存，若界面未更新，请重新打开图谱或仓库；备份：'+str(backup))

if __name__=='__main__':main()
