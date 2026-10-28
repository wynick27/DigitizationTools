"""Byte-preserving per-page text edits with external-change guards and backups."""
import hashlib,json,os,re,uuid
from pathlib import Path

def apply_review_source(manager,specialocr_root):
 """One-time startup configuration migration; do not overwrite either text file."""
 root=Path(specialocr_root)
 source=root/'output/multi_ruby_review_20260916/renso/てにをは連想表現辞典_gemini.txt'
 if not source.is_file():return False
 projects=manager.get_projects()
 project=next((p for p in projects if p.get('name')=='てにをは連想表現辞典'),None)
 if not project or project.get('furigana_working_source_v1'):return False
 # Keep the previous configuration recoverable before changing source paths.
 import shutil
 config=Path(manager.filepath)
 if config.exists():shutil.copy2(config,config.with_name(config.name+'.before-furigana-'+uuid.uuid4().hex+'.bak'))
 project['furigana_previous_left']=project.get('text_path_left','')
 project.update(text_path_left=str(source),furigana_text_path=str(source),furigana_model='renso',furigana_specialocr_root=str(root),furigana_working_source_v1=True)
 manager.save();return True

class PagedDocument:
 def __init__(self,path):
  self.path=Path(path);self.reload()
 def reload(self):
  self.raw=self.path.read_bytes();self.text=self.raw.decode('utf8');self.parts={}
  marks=list(re.finditer(r'<(\d+)>',self.text));counts={}
  for i,m in enumerate(marks):
   n=int(m[1]);counts[n]=counts.get(n,0)+1
   self.parts[n]=(m.end(),marks[i+1].start() if i+1<len(marks) else len(self.text))
  self.duplicates={n for n,c in counts.items() if c>1}
 def page(self,n):
  if n in self.duplicates:raise ValueError('页码重复，禁止编辑')
  if n not in self.parts:raise ValueError('所选文本没有当前页码')
  a,b=self.parts[n];return self.text[a:b]
 def save(self,n,value):
  old=self.page(n)
  if re.search(r'<\d+>',value):raise ValueError('正文中不能新增页码标记')
  value=value.replace('\r\n','\n').replace('\r','\n')
  if '\r\n' in old:value=value.replace('\n','\r\n')
  if self.path.read_bytes()!=self.raw:raise ValueError('文件已被其他工具修改；未写入。请另存草稿后重新载入。')
  a,b=self.parts[n];after=(self.text[:a]+value+self.text[b:]).encode('utf8')
  folder=self.path.parent/'.furigana_history';folder.mkdir(exist_ok=True)
  digest=hashlib.sha256(self.raw).hexdigest();backup=folder/(digest+'.txt')
  if not backup.exists():backup.write_bytes(self.raw)
  key=uuid.uuid4().hex;record=dict(page=n,source=str(self.path),before=digest,after=hashlib.sha256(after).hexdigest(),old=old,new=value,status='prepared')
  journal=folder/(key+'.json');journal.write_text(json.dumps(record,ensure_ascii=False),encoding='utf8')
  temp=self.path.with_name(self.path.name+'.'+key+'.tmp')
  with temp.open('xb') as f:f.write(after);f.flush();os.fsync(f.fileno())
  if self.path.read_bytes()!=self.raw:temp.unlink();raise ValueError('写入前原文变化，已取消')
  os.replace(temp,self.path);record['status']='applied';journal.write_text(json.dumps(record,ensure_ascii=False),encoding='utf8');self.reload()
