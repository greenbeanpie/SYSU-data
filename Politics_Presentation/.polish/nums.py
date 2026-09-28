# -*- coding: utf-8 -*-
import os, sys, io, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from pptx import Presentation
os.chdir(r'C:\Users\hmz\Documents\SYSU-data\Politics_Presentation')

def alltext(path):
    prs = Presentation(path)
    out = []
    for i, s in enumerate(prs.slides, 1):
        for sh in s.shapes:
            if sh.has_text_frame: out.append(sh.text_frame.text)
            if sh.has_table:
                for r in sh.table.rows:
                    for c in r.cells: out.append(c.text)
        if s.has_notes_slide: out.append(s.notes_slide.notes_text_frame.text)
    return '\n'.join(out)

num = re.compile(r'\d+(?:[.,]\d+)*%?')
a = sorted(num.findall(alltext('科技进步与劳动者待遇_GPT初稿.backup.pptx')))
b = sorted(num.findall(alltext('科技进步与劳动者待遇_终稿.pptx')))
print('numeric tokens orig=%d final=%d' % (len(a), len(b)))
print('IDENTICAL' if a == b else 'DIFFERENT')
if a != b:
    from collections import Counter
    ca, cb = Counter(a), Counter(b)
    for k in sorted(set(ca) | set(cb)):
        if ca[k] != cb[k]:
            print('  %r: orig=%d final=%d' % (k, ca[k], cb[k]))
