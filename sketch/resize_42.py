import json

F = 42000.0 / 39000.0
CFG = r'D:\YesThisAPapka\opencode\minecraft-blueprint\kompass3d-plan-builder-main\sketch\floor_10_sketch.json'
STAIR = r'C:\Users\vlad\AppData\Local\Temp\opencode\stair_layer.json'
OUT = r'D:\YesThisAPapka\opencode\minecraft-blueprint\kompass3d-plan-builder-main\sketch\stair_layer.json'

cfg = json.load(open(CFG, encoding='utf-8'))
for r in cfg['rooms']:
    r['rect'] = [round(r['rect'][0] * F), r['rect'][1],
                 round(r['rect'][2] * F), r['rect'][3]]
sl = cfg['stair_lift']
for key in ('stair', 'elevator'):
    rect = sl[key]['rect']
    rect[0] = round(rect[0] * F)
    rect[2] = round(rect[2] * F)
cfg['metadata']['assumptions'] = [
    'Г-образная форма: правое крыло x 0..42000, y 7500..30000; '
    'левая нога x 0..22077, y 0..7500.',
    'Габарит 42000 x 30000 мм (42 x 30 м).',
    'Холл собран из прямоугольников с group=corridor, '
    'внутренних перегородок в нём нет.',
    'Двери и окна — по эскизу, на слое «Окна_и_двери».',
]
json.dump(cfg, open(CFG, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)

stair = json.load(open(STAIR, encoding='utf-8'))
for o in stair:
    for key in ('x', 'x1', 'x2'):
        if key in o:
            o[key] = round(o[key] * F, 3)
json.dump(stair, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print('scaled', len(cfg['rooms']), 'rooms;', len(stair), 'stair objects')
