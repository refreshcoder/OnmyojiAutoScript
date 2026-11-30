# This Python file uses the following encoding: utf-8
"""
YYS-login-badge-patch 回归用例。

2026-11-25 09:41/09:50 客户端更新（2.8.85.2408650）后，登录页左下角的「适龄提示」徽章
从**绿色 8+**（x=178..231, y=572..632）换成了**橙色 16+**（x=13..66, y=564..621）。
`I_LOGIN_8` 是「我现在在登录页」的闸门，匹配分从 1.0000 掉到 0.5822（阈值 0.8），
于是两台号一起卡死：

    APP LOGIN -> Add stuck record: LOGIN_CHECK -> 每 10s 只打一行 [Device Orientation]
    -> 300s 看门狗 "Waiting for {'LOGIN_CHECK'}" -> 重启客户端 -> 又卡
    实测每轮 634s，号A 09:57/10:08/10:19、号B 10:07/10:17 无限循环，
    「进入游戏」按钮就在屏幕正中却一次都没点。

修法：新增 I_LOGIN_8_16 模板，闸门改成「两个徽章认一个」。
跑法：python tests/test_login_badge.py
"""
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tasks.Restart.assets import RestartAssets as A  # noqa: E402

FAILS = []


def check(name, cond, detail=''):
    if cond:
        print(f'  ok   {name}')
    else:
        FAILS.append(name)
        print(f'  FAIL {name}' + (f'  ({detail})' if detail else ''))


def template(rule):
    return cv2.imread(str(ROOT / rule.file.replace('./', '')))


def canvas_with(rule):
    """把模板贴到它自己的 roi_front 上，模拟「这个版本的登录页」。"""
    tpl = template(rule)
    x, y, w, h = rule.roi_front
    im = np.zeros((720, 1280, 3), np.uint8)
    im[y:y + h, x:x + w] = tpl
    return im


def score(rule, image):
    x, y, w, h = rule.roi_back
    res = cv2.matchTemplate(image[y:y + h, x:x + w], template(rule), cv2.TM_CCOEFF_NORMED)
    return float(res.max())


def test_assets_defined_and_geometry_valid():
    for name in ('I_LOGIN_8', 'I_LOGIN_8_16'):
        rule = getattr(A, name, None)
        check(f'{name} 已定义', rule is not None)
        if rule is None:
            continue
        tpl = template(rule)
        check(f'{name} 模板文件存在', tpl is not None)
        check(f'{name} 模板尺寸与 roi_front 一致（不一致永远匹配不上）',
              (tpl.shape[0], tpl.shape[1]) == (rule.roi_front[3], rule.roi_front[2]))
        x, y, w, h = rule.roi_front
        bx, by, bw, bh = rule.roi_back
        check(f'{name} roi_back 包住 roi_front',
              bx <= x and by <= y and bx + bw >= x + w and by + bh >= y + h)


def test_new_login_page_matches_new_badge_only():
    page = canvas_with(A.I_LOGIN_8_16)
    s_new = score(A.I_LOGIN_8_16, page)
    s_old = score(A.I_LOGIN_8, page)
    check(f'新登录页命中 I_LOGIN_8_16（{s_new:.3f} >= {A.I_LOGIN_8_16.threshold}）',
          s_new >= A.I_LOGIN_8_16.threshold)
    check(f'新登录页不命中旧 I_LOGIN_8（{s_old:.3f} < {A.I_LOGIN_8.threshold}）—— 这就是事故现场',
          s_old < A.I_LOGIN_8.threshold)


def test_old_login_page_still_matches_old_badge():
    # 不能只顾新客户端：徽章内容随版本变，旧模板必须仍然有效
    page = canvas_with(A.I_LOGIN_8)
    s_old = score(A.I_LOGIN_8, page)
    s_new = score(A.I_LOGIN_8_16, page)
    check(f'旧登录页仍然命中 I_LOGIN_8（{s_old:.3f}）', s_old >= A.I_LOGIN_8.threshold)
    check(f'旧登录页不命中 I_LOGIN_8_16（{s_new:.3f}）', s_new < A.I_LOGIN_8_16.threshold)


def test_gate_accepts_either_badge():
    src = (ROOT / 'tasks/Restart/login.py').read_text(encoding='utf-8')
    body = src.split('def _app_handle_login')[1]
    check('闸门同时认 I_LOGIN_8 和 I_LOGIN_8_16',
          'self.appear(self.I_LOGIN_8) or self.appear(self.I_LOGIN_8_16)' in body)
    # 闸门认哪些徽章、不命中时干什么 —— 用语义断言而不是精确字符串。
    # 合并上游后这里多了 I_LOGIN_16（上游 #34 的徽章），精确匹配会误报；
    # 断言应该表达"意图"，不该锁死某次编辑后的排版。
    _gate = [ln for ln in body.splitlines()
             if ln.strip().startswith('if not (self.appear(self.I_LOGIN_8)')]
    check('找到登录闸门', len(_gate) == 1, f'实际 {len(_gate)} 处')
    if _gate:
        _g = _gate[0]
        for _badge in ('I_LOGIN_8', 'I_LOGIN_8_16', 'I_LOGIN_16'):
            check(f'闸门认 {_badge}', f'self.{_badge}' in _g)
        # 不命中时必须是 continue（干等），不能是点击
        _after = body.split(_g, 1)[1]
        _lines = [ln.strip() for ln in _after.splitlines() if ln.strip() and not ln.strip().startswith('#')]
        check('不命中时干等（continue），不乱点', _lines and _lines[0] == 'continue',
              f'实际下一句是 {_lines[0] if _lines else "空"}')
    # 进入游戏的点击必须在闸门之后
    check('进入游戏的点击在闸门之后',
          body.index('I_LOGIN_8_16') < body.index('O_LOGIN_ENTER_GAME_ORIGIN, interval=3'))


def test_client_update_handler_also_accepts_new_badge():
    # _handle_client_update 里也用 I_LOGIN_8 判断「已经在登录页了」，同样要兼容新徽章
    src = (ROOT / 'tasks/Restart/login.py').read_text(encoding='utf-8')
    upd = src.split('def _handle_client_update')[1].split('\n    def ')[0]
    check('客户端更新处理认得新徽章',
          'I_LOGIN_8_16' in upd or 'I_LOGIN_8' not in upd)


if __name__ == '__main__':
    for case in [v for k, v in sorted(globals().items()) if k.startswith('test_')]:
        print(case.__name__)
        case()
    print('\n%d failed' % len(FAILS))
    sys.exit(1 if FAILS else 0)