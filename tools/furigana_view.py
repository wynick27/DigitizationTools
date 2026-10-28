"""Furigana workspace: subprocess detection, explicit editing, guarded file saves."""
import json,re,tempfile,difflib
from pathlib import Path
from PyQt6.QtCore import Qt,QProcess,QTimer
from PyQt6.QtGui import QTextCursor,QKeySequence,QShortcut,QColor
from PyQt6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QPushButton,QLabel,QLineEdit,
 QComboBox,QDoubleSpinBox,QListWidget,QPlainTextEdit,QTextEdit,QFileDialog,QMessageBox,QSplitter)
from tools.furigana_document import PagedDocument

def qtpos(text,n):return len(text[:n].encode('utf-16-le'))//2
def pypos(text,n):return len(text.encode('utf-16-le')[:n*2].decode('utf-16-le',errors='ignore'))

class FuriganaView(QWidget):
 def __init__(self,host):
  super().__init__(host);self.host=host;self.doc=None;self.page_number=None;self.baseline='';self.rows=[];self.process=None;self.overlays=[];self.busy=False;self.saved_paths=set()
  layout=QVBoxLayout(self);bar=QHBoxLayout();layout.addLayout(bar)
  self.path=QLineEdit();self.path.setReadOnly(True);bar.addWidget(self.path,1)
  choose=QPushButton('选择分页文本');choose.clicked.connect(self.choose_file);bar.addWidget(choose)
  self.model=QComboBox()
  for label,key in [('連想／竖排 v5','renso'),('てにをは／竖排 v5','tenioha'),('集英社／竖排 v5','shueisha'),('语感／竖排分割','gokan'),('汉日辞海／横排分割','horizontal')]:self.model.addItem(label,key)
  bar2=QHBoxLayout();layout.addLayout(bar2);bar2.addWidget(self.model)
  self.threshold=QDoubleSpinBox();self.threshold.setRange(.05,.99);self.threshold.setSingleStep(.05);self.threshold.setValue(.5);bar2.addWidget(QLabel('候选阈值'));bar2.addWidget(self.threshold)
  self.detect=QPushButton('检测本页 ruby');self.detect.clicked.connect(self.detect_page);bar2.addWidget(self.detect)
  save=QPushButton('保存本页到所选文本');save.clicked.connect(self.save);bar2.addWidget(save)
  refresh=QPushButton('重新载入');refresh.clicked.connect(self.reload);bar2.addWidget(refresh)
  draft=QPushButton('另存草稿');draft.clicked.connect(self.save_draft);bar2.addWidget(draft)
  self.message=QLabel('检测结果是候选；确认后才修改正文。');self.message.setWordWrap(True);layout.addWidget(self.message)
  split=QSplitter();layout.addWidget(split,1);self.list=QListWidget();self.list.currentRowChanged.connect(self.locate);split.addWidget(self.list)
  self.editor=QPlainTextEdit();self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth);self.editor.textChanged.connect(self.edited);split.addWidget(self.editor);split.setSizes([220,650])
  line=QHBoxLayout();layout.addLayout(line);self.word=QLineEdit();self.word.setReadOnly(True);line.addWidget(QLabel('选中汉字'));line.addWidget(self.word)
  self.reading=QLineEdit();self.reading.setPlaceholderText('留空添加[]待补');line.addWidget(QLabel('读音'));line.addWidget(self.reading)
  lookup=QPushButton('查读音');lookup.clicked.connect(self.lookup);line.addWidget(lookup)
  self.readings=QComboBox();self.readings.activated.connect(lambda i:self.reading.setText(self.readings.itemText(i)));line.addWidget(self.readings)
  line2=QHBoxLayout();layout.addLayout(line2);line2.addWidget(QLabel('替换紧邻的误识别文字（可空）'));self.garbage=QLineEdit();line2.addWidget(self.garbage)
  apply=QPushButton('添加／替换注音');apply.clicked.connect(self.apply_ruby);line2.addWidget(apply)
  undo=QPushButton('撤销');undo.clicked.connect(self.editor.undo);line2.addWidget(undo)
  self.editor.selectionChanged.connect(self.selection_changed)
  # The main window's existing Ctrl+S routes to save(); avoid duplicate shortcuts.
 def dirty(self):return self.editor.toPlainText()!=self.baseline
 def warn(self,text):self.message.setText(text)
 def may_leave(self):
  if self.busy:self.warn('检测／查音仍在进行，请稍候。');return False
  if not self.dirty():return True
  answer=QMessageBox.question(self,'未保存正文','保存当前页后继续？',QMessageBox.StandardButton.Save|QMessageBox.StandardButton.Discard|QMessageBox.StandardButton.Cancel)
  if answer==QMessageBox.StandardButton.Save:return self.save()
  if answer==QMessageBox.StandardButton.Discard:self.editor.setPlainText(self.baseline);return True
  return False
 def activate(self):
  self.bound_project=self.host.project_config.get('name')
  index=self.model.findData(self.host.project_config.get('furigana_model','renso'));self.model.setCurrentIndex(max(0,index))
  if not self.doc:
   path=self.host.project_config.get('furigana_text_path') or self.host.project_config.get('text_path_left')
   if path and Path(path).exists():self.open_file(path)
  self.page_number=None;self.baseline='';self.editor.clear()
  self.show();self.on_page_loaded(self.host.current_loaded_page);return True
 def request_deactivate(self):
  if not self.may_leave():return False
  if self.doc and self.page_number in self.doc.parts and self.page_number not in self.doc.duplicates:
   try:self.doc.reload();self.sync_host()
   except Exception as e:self.warn(str(e));return False
  self.clear_overlays();self.hide();return True
 def choose_file(self):
  if not self.may_leave():return
  p,_=QFileDialog.getOpenFileName(self,'选择含<页码>标记的UTF-8文本',self.path.text(),'分页文本 (*.txt *.md);;所有文件 (*)')
  if p:self.open_file(p)
 def open_file(self,path):
  try:
   doc=PagedDocument(path)
   if not doc.parts:raise ValueError('文本没有<页码>标记')
   self.doc=doc;self.path.setText(str(doc.path));self.page_number=None
   self.host.project_config['furigana_text_path']=str(doc.path);self.host.config_manager.save()
   self.on_page_loaded(self.host.current_loaded_page)
  except Exception as e:self.warn(str(e))
 def on_page_loaded(self,n):
  project=self.host.project_config.get('name')
  if self.isVisible() and getattr(self,'bound_project',project)!=project:
   if self.dirty() or self.busy:self.warn('项目已切换，请先保存旧项目草稿；不会向新项目应用结果。');return
   self.bound_project=project;self.doc=None;self.page_number=None;self.baseline='';self.editor.clear();self.path.clear();self.rows=[];self.list.clear();self.clear_overlays()
   path=self.host.project_config.get('furigana_text_path') or self.host.project_config.get('text_path_left')
   if path and Path(path).exists():self.open_file(path)
   return
  if not self.isVisible() or not self.doc or n is None:return
  if n==self.page_number:return
  # Main window calls may_leave BEFORE changing pages; never silently discard.
  if self.dirty():self.warn('旧页尚未保存，已保留编辑内容。');return
  try:
   self.doc.reload();value=self.doc.page(n);self.page_number=n;self.baseline=value.replace('\r\n','\n').replace('\r','\n');self.editor.setPlainText(self.baseline)
   self.rows=[];self.list.clear();self.clear_overlays();self.warn(f'第 {n} 页；选择模型后检测本页。')
  except Exception as e:
   self.page_number=n;self.baseline='';self.editor.clear();self.rows=[];self.list.clear();self.clear_overlays();self.warn(str(e))
 def reload(self):
  if not self.may_leave():return
  n=self.page_number;self.page_number=None;self.on_page_loaded(n)
 def edited(self):
  self.editor.setExtraSelections([])
  if self.dirty():self.warn('正文尚未保存；其余候选会随编辑更新位置，无需重新检测。')
 def current_position(self,r):
  old=self.detected_text;new=self.editor.toPlainText();h=r.get('location');near=r.get('approximate')
  blocks=difflib.SequenceMatcher(None,old,new,autojunk=False).get_matching_blocks()
  if h:
   for a,b,n in blocks:
    if a<=h['start'] and h['end']<=a+n:
     return b+h['start']-a,b+h['end']-a,True
  start=h['start'] if h else near['offset'] if near else None
  if start is None:return None
  for a,b,n in blocks:
   if a<=start<a+n:return b+start-a,b+start-a,False
  # Changed parent: keep navigation nearby, never select a guessed replacement.
  a,b,n=min(blocks,key=lambda v:min(abs(start-v[0]),abs(start-v[0]-v[2])))
  p=max(0,min(len(new),b+min(n,max(0,start-a))))
  return p,p,False
 def highlight_text(self,start,end,exact):
  text=self.editor.toPlainText();mark=QTextEdit.ExtraSelection();c=self.editor.textCursor()
  if not exact:start=max(0,start-12);end=min(len(text),end+16)
  c.setPosition(qtpos(text,start));c.setPosition(qtpos(text,end),QTextCursor.MoveMode.KeepAnchor)
  mark.cursor=c;mark.format.setBackground(QColor('#ffd166' if not exact else '#a8e6b1'));mark.format.setForeground(QColor('#111111'))
  self.editor.setExtraSelections([mark])
 def selection_changed(self):
  value=self.editor.textCursor().selectedText();self.word.setText(value if re.fullmatch('[一-鿿々]+',value) else '')
 def save_draft(self):
  path,_=QFileDialog.getSaveFileName(self,'另存本页草稿','','文本 (*.txt)')
  if path:Path(path).write_text(self.editor.toPlainText(),encoding='utf8')
 def save(self):
  if not self.doc or self.page_number is None:return False
  try:
   self.doc.save(self.page_number,self.editor.toPlainText());self.baseline=self.editor.toPlainText();self.saved_paths.add(str(self.doc.path.resolve()))
   self.sync_host();self.warn('已保存到 '+str(self.doc.path));return True
  except Exception as e:self.warn(str(e));return False
 def sync_host(self):
  # Avoid leaving an older in-memory source that can overwrite this saved page.
  h=self.host;n=self.page_number;path=self.doc.path.resolve()
  pages={p:self.doc.page(p).replace('\r\n','\n').replace('\r','\n') for p in self.doc.parts if p not in self.doc.duplicates};value=pages[n]
  if h.project_config.get('text_path_left') and Path(h.project_config['text_path_left']).resolve()==path:
   h.pages_left.clear();h.pages_left.update(pages);h.comparison_sources.left.replace_pages(h.pages_left)
   if h.current_loaded_page==n:
    h.edit_left.blockSignals(True);h.edit_left.setPlainText(value);h.edit_left.blockSignals(False)
  for i,c in enumerate(getattr(h,'right_text_candidates',[])):
   if c.get('path') and Path(c['path']).resolve()==path:
    h.right_candidate_pages.setdefault(i,{}).clear();h.right_candidate_pages[i].update(pages)
    if i==h.current_right_candidate_index and h.current_loaded_page==n:
     h.edit_right.blockSignals(True);h.edit_right.setPlainText(value);h.edit_right.blockSignals(False)
 def clear_overlays(self):
  for item in self.overlays:
   try:self.host.image_view.scene.removeItem(item)
   except RuntimeError:pass
  self.overlays=[]
 def launch(self,request,callback):
  if self.busy:return
  root=Path(self.host.project_config.get('furigana_specialocr_root',str(Path(__file__).resolve().parents[2]/'SpecialOCR')))
  python=root.parent/'现代汉日辞海/.venv/Scripts/python.exe';worker=root/'integrations/digitization_furigana/ruby_worker.py'
  if not python.exists() or not worker.exists():self.warn('缺少SpecialOCR运行环境：'+str(root));return
  self.temp=tempfile.TemporaryDirectory(prefix='furigana_');folder=Path(self.temp.name)
  if 'pixmap' in request:
   image=folder/'page.png';request.pop('pixmap').save(str(image));request['image']=str(image)
  (folder/'request.json').write_text(json.dumps(request,ensure_ascii=False),encoding='utf8')
  self.busy=True;self.detect.setEnabled(False);self.process=QProcess(self)
  self.process.setProgram(str(python));self.process.setArguments(['-B',str(worker),str(folder/'request.json'),str(folder/'result.json')])
  self.process.setWorkingDirectory(str(root));self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
  def finished(code,*_):
   self.busy=False;self.detect.setEnabled(True)
   try:
    if code!=0 or not (folder/'result.json').exists():raise ValueError(bytes(self.process.readAllStandardOutput()).decode('utf8',errors='replace')[-1600:] or '检测进程失败')
    callback(json.loads((folder/'result.json').read_text('utf8')))
   except Exception as e:self.warn(str(e))
   finally:self.temp.cleanup()
  self.process.finished.connect(finished)
  def failed(error):
   if error==QProcess.ProcessError.FailedToStart:
    self.busy=False;self.detect.setEnabled(True);self.temp.cleanup()
   self.warn('检测进程无法启动或异常退出')
  self.process.errorOccurred.connect(failed)
  self.process.start();self.warn('正在运行，请稍候；正文仍可编辑，过期结果不会应用。')
 def detect_page(self):
  if not self.doc or self.page_number!=self.host.current_loaded_page:return
  pix=self.host.get_page_pixmap(self.page_number)
  if pix is None or pix.isNull():self.warn('当前页没有原图');return
  n=self.page_number+self.host.project_config.get('page_offset',0);directory=Path(self.host.project_config.get('ocr_json_path') or '.')
  files=list(directory.glob(f'page_{n}_chrome-lens.json'))
  if not files:self.warn('未找到本页Chrome Lens坐标；仍检测图像，正文位置需手选。')
  text=self.editor.toPlainText();page=self.page_number
  def done(result):
   if page!=self.page_number or text!=self.editor.toPlainText():self.warn('正文或页码已变化，请重新检测');return
   self.detected_text=text;self.rows=result['records'];self.list.clear();self.clear_overlays()
   from PyQt6.QtGui import QPen,QColor
   for i,r in enumerate(self.rows):
    h=r.get('location');self.list.addItem(f'{i+1}. '+(h['parent'] if h else '附近位置／待选词')+f" · {r['score']:.2f}")
    x,y,X,Y=r['bbox'];pen=QPen(QColor('#df3535'));pen.setWidth(2);self.overlays.append(self.host.image_view.scene.addRect(x,y,X-x,Y-y,pen))
   self.warn(f'第 {page} 页：{len(self.rows)} 个候选，尚未人工确认。点击列表定位。')
  self.launch(dict(pixmap=pix,text=text,lens=str(files[0]) if files else None,mode=self.model.currentData(),threshold=self.threshold.value()),done)
 def locate(self,index):
  if not 0<=index<len(self.rows):return
  self.reading.clear();self.readings.clear();self.garbage.clear()
  r=self.rows[index];x,y,X,Y=r['bbox'];self.host.image_view.set_highlight_bboxes([(x,y,X-x,Y-y,'word')],ensure_visible=True)
  position=self.current_position(r)
  if position is None:self.editor.setExtraSelections([]);self.warn('没有可用OCR位置，请在正文中选词');return
  start,end,exact=position;text=self.editor.toPlainText();cursor=self.editor.textCursor();cursor.setPosition(qtpos(text,start));cursor.setPosition(qtpos(text,end),QTextCursor.MoveMode.KeepAnchor)
  self.editor.setTextCursor(cursor);self.editor.centerCursor();self.highlight_text(start,end,exact);self.editor.setFocus();self.warn('绿色为正文建议；可继续处理其它候选，无需重跑' if exact else '黄色为大致位置，请在高亮附近选中正确汉字；其它候选仍可用')
 def lookup(self):
  cursor=self.editor.textCursor();word=cursor.selectedText()
  if not re.fullmatch('[一-鿿々]+',word):self.warn('请先选中正文汉字');return
  text=self.editor.toPlainText();end=pypos(text,cursor.selectionEnd());selection=(cursor.selectionStart(),cursor.selectionEnd())
  def done(r):
   now=self.editor.textCursor()
   if text!=self.editor.toPlainText() or selection!=(now.selectionStart(),now.selectionEnd()):return
   self.readings.clear();self.readings.addItems(r['readings']);self.reading.setText(r['readings'][0] if len(r['readings'])==1 else '')
   self.warn('词典读音建议，请核对' if r['readings'] else '未找到读音，可手填')
  self.launch(dict(word=word,tail=text[end:]),done)
 def apply_ruby(self):
  c=self.editor.textCursor();word=c.selectedText();reading=self.reading.text().strip();text=self.editor.toPlainText()
  if not re.fullmatch('[一-鿿々]+',word) or (reading and not re.fullmatch('[ぁ-ゖァ-ヺー]+',reading)):self.warn('请选择汉字；读音只能填写假名，也可留空添加[]');return
  a,b=pypos(text,c.selectionStart()),pypos(text,c.selectionEnd());tail=text[b:];existing=re.match(r'\[[ぁ-ゖァ-ヺー]*\]',tail);old=existing[0] if existing else ''
  explicit=self.garbage.text()
  if not reading and existing:self.warn('已有注音，空读音不会清除它；请填写替换读音');return
  if not reading and explicit:self.warn('请填写读音后再替换误识别文字，避免丢失正文');return
  if not existing and explicit:
   if len(explicit)>32 or re.search(r'[\s<>\[\]]',explicit) or not tail.startswith(explicit):self.warn('误识别文字与紧邻正文不一致');return
   old=explicit
  if not old and tail[:len(reading)].translate(str.maketrans('ぁぃぅぇぉァィゥェォ','あいうえおアイウエオ'))==reading:old=tail[:len(reading)]
  c.beginEditBlock();c.setPosition(qtpos(text,a));c.setPosition(qtpos(text,b+len(old)),QTextCursor.MoveMode.KeepAnchor);c.insertText(word+'['+reading+']');c.endEditBlock();self.editor.setTextCursor(c);self.warn('已修改编辑内容，可撤销；点击顶部保存才写入文件。')
