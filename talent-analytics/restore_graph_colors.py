"""Restore the native Obsidian graph color groups without changing other options."""
import json
import pathlib
import shutil
from datetime import datetime

ROOT = pathlib.Path(__file__).resolve().parent
GRAPH = ROOT/'vault'/'.obsidian'/'graph.json'
COLORS = [('候选人',0x4285F4),('学校',0x34A853),('公司',0xFB8C00),('教育经历',0x00ACC1),('工作经历',0x8E44AD),('岗位',0xDB4437)]

def main():
    config=json.loads(GRAPH.read_text(encoding='utf-8-sig'))
    backup=ROOT/'backups'/('graph-settings-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.json')
    backup.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(GRAPH,backup)
    config['colorGroups']=[{'query':'tag:#图谱/'+name,'color':{'a':1,'rgb':rgb}} for name,rgb in COLORS]
    config['showTags']=False
    GRAPH.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('已恢复六个颜色组，设置备份：'+str(backup))

if __name__=='__main__': main()
