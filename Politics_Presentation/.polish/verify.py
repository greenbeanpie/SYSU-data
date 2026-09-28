# -*- coding: utf-8 -*-
import os, sys, io, re, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from pptx import Presentation
os.chdir(r'C:\Users\hmz\Documents\SYSU-data\Politics_Presentation')

A = Presentation('科技进步与劳动者待遇_GPT初稿.backup.pptx')
B = Presentation('科技进步与劳动者待遇_终稿.pptx')

def collect(prs):
    data = []
    for i, s in enumerate(prs.slides, 1):
        for si, sh in enumerate(s.shapes):
            if sh.has_text_frame:
                for pi, p in enumerate(sh.text_frame.paragraphs):
                    data.append(('S%d shape%d/p%d' % (i, si, pi),
                                 ''.join(r.text for r in p.runs),
                                 [ (r.font.size, r.font.bold, r.font.name) for r in p.runs ]))
            if sh.has_table:
                for ri, row in enumerate(sh.table.rows):
                    for ci, cell in enumerate(row.cells):
                        for pi, p in enumerate(cell.text_frame.paragraphs):
                            data.append(('S%d tbl%d.r%dc%d/p%d' % (i, si, ri, ci, pi),
                                         ''.join(r.text for r in p.runs),
                                         [(r.font.size, r.font.bold, r.font.name) for r in p.runs]))
        if s.has_notes_slide:
            for pi, p in enumerate(s.notes_slide.notes_text_frame.paragraphs):
                data.append(('S%d notes/p%d' % (i, pi),
                             ''.join(r.text for r in p.runs),
                             [(r.font.size, r.font.bold, r.font.name) for r in p.runs]))
    return data

a, b = collect(A), collect(B)
print('paragraph slots: orig=%d final=%d' % (len(a), len(b)))
assert len(a) == len(b), 'SLOT COUNT MISMATCH'
assert [x[0] for x in a] == [x[0] for x in b], 'SLOT ORDER MISMATCH'

changed = [k for k, x, y in zip((x[0] for x in a), a, b) if x[1] != y[1]]
print('changed paragraphs: %d' % len(changed))
print('unchanged: %d' % (len(a) - len(changed)))

# 格式漂移检查：所有未改动段落格式必须一致；改动段落的 run 样式也须一致
style_drift = []
for x, y in zip(a, b):
    if x[2] != y[2]:
        style_drift.append((x[0], x[2], y[2]))
print('style drift (any paragraph): %d' % len(style_drift))
for d in style_drift[:10]:
    print('   ', d)

# 引用标记完整性
pat = re.compile(r'\[(\d)\]')
def marks(prs, scope):
    s = set()
    for i, sl in enumerate(prs.slides, 1):
        if scope == 'body':
            txt = []
            for sh in sl.shapes:
                if sh.has_text_frame: txt.append(sh.text_frame.text)
                if sh.has_table:
                    for row in sh.table.rows:
                        for c in row.cells: txt.append(c.text)
            s |= set(pat.findall(' '.join(txt)))
        else:
            if sl.has_notes_slide:
                s |= set(pat.findall(sl.notes_slide.notes_text_frame.text))
    return s

print('\n引用标记(正文) orig=%s final=%s' % (sorted(marks(A,'body')), sorted(marks(B,'body'))))
print('引用标记(备注) orig=%s final=%s' % (sorted(marks(A,'notes')), sorted(marks(B,'notes'))))
