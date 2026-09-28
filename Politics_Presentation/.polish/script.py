# -*- coding: utf-8 -*-
import os, sys, io, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from pptx import Presentation
os.chdir(r'C:\Users\hmz\Documents\SYSU-data\Politics_Presentation')
prs = Presentation('科技进步与劳动者待遇_终稿.pptx')
for i, s in enumerate(prs.slides, 1):
    if not s.has_notes_slide: continue
    txt = s.notes_slide.notes_text_frame.text
    body = txt.split('参考资料')[0].strip()
    if not body: continue
    print('\n' + '-'*60)
    print('第%d页' % i)
    for para in body.split('\n'):
        if para.strip(): print(para.strip())
