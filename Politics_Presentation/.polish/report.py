# -*- coding: utf-8 -*-
import os, sys, io, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
os.chdir(r'C:\Users\hmz\Documents\SYSU-data\Politics_Presentation')
rs = json.load(open('.polish/changes.json', encoding='utf-8'))

L = []
L.append('# 润色对照表\n')
L.append('原始文件：`科技进步与劳动者待遇_GPT初稿.pptx`  ')
L.append('终稿文件：`科技进步与劳动者待遇_终稿.pptx`  ')
L.append('改动段落：%d 处（其中引文标记 run 原样保留）\n' % len(rs))
L.append('> 说明：仅改写文字，字体、字号、颜色、位置、表格与图片均未改动；')
L.append('> 所有数据、出处与限定语（"工作论文""相关""可能"等）保持原样。\n')

cur = None
for r in rs:
    if r['slide'] != cur:
        cur = r['slide']
        L.append('\n## 第 %d 页\n' % cur)
    loc = r['slot']
    kind = '备注讲稿' if loc.startswith('notes/') else '页面正文'
    L.append('**%s** `%s`\n' % (kind, loc))
    L.append('- 原：%s' % r['old'])
    newline = r['new'] + r['kept']
    if r['old'] == newline:
        L.append('- 新：（未变更）')
    else:
        L.append('- 新：%s' % newline)
    L.append('')

open('.polish/changes.md', 'w', encoding='utf-8').write('\n'.join(L))
print('已生成 .polish/changes.md  (%d 处改动)' % len(rs))
