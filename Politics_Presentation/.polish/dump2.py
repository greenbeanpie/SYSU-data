# -*- coding: utf-8 -*-
import os, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from pptx import Presentation
os.chdir(r'C:\Users\hmz\Documents\SYSU-data\Politics_Presentation')
prs = Presentation('科技进步与劳动者待遇_终稿.pptx')
for i, s in enumerate(prs.slides, 1):
    print('\n' + '='*66)
    print('第%d页' % i)
    for sh in s.shapes:
        if sh.has_text_frame and sh.text_frame.text.strip():
            for p in sh.text_frame.paragraphs:
                t = ''.join(r.text for r in p.runs)
                if t.strip(): print('  T| ' + t)
        if sh.has_table:
            for r in sh.table.rows:
                print('  TB| ' + ' || '.join(c.text.replace('\n',' / ') for c in r.cells))
