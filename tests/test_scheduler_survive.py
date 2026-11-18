# This Python file uses the following encoding: utf-8
"""
YYS-idle-pending-patch / YYS-restart-survive-patch 回归用例。

两个都是「卡重启」的放大器，不是根因（根因在 CG 识别，见 test_restart_cg_skip.py）：
  * 空闲等待里 task_call 排进来的 Restart 要等到下一个排期任务才被执行
    （实测 11-18 00:29:45 号B 排队，04:01:04 才跑，中间 3h31m 客户端崩在桌面）；
  * 同一任务连败 3 次走 Request human takeover -> exit(1)，实例进程没了没人拉起
    （实测 11-17 停 6 小时、11-18 停 5h41m）。
跑法：python tests/test_scheduler_survive.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import script as S  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

FAILS = []


def check(name, cond):
    if cond:
        print(f'  ok   {name}')
    else:
        FAILS.append(name)
        print(f'  FAIL {name}')


class FakeConfig:
    def __init__(self, pending):
        self.pending_task = pending
        self.update_calls = 0

    def update_scheduler(self):
        self.update_calls += 1


def code(text):
    """去掉注释行：注释里会提到 should_reload()/exit(1) 这些名字，留着会误判顺序。"""
    return '\n'.join(l for l in text.splitlines() if not l.strip().startswith('#'))


class FakeScript:
    pending_during_wait = S.Script.pending_during_wait


def task_fn(command, offset=0):
    return SimpleNamespace(command=command, next_run=datetime.now() + timedelta(seconds=offset))


def test_pending_during_wait_detects_due_task():
    f = FakeScript()
    f.config = FakeConfig([task_fn('Restart')])
    check('有到期任务 -> True', f.pending_during_wait() is True)
    check('会先刷新调度器再判断', f.config.update_calls == 1)


def test_pending_during_wait_debounce_no_spin():
    # anti_ban 把 next_run 推到将来时，「打断 -> 重取 -> 又等到同一时间 -> 又打断」会
    # 5 秒一轮空转。同一组 (command, next_run) 只打断一次。
    f = FakeScript()
    due = task_fn('Restart')
    f.config = FakeConfig([due])
    check('第一次打断', f.pending_during_wait() is True)
    check('同一组 (command, next_run) 不重复打断', f.pending_during_wait() is False)
    check('连续空转不会连续打断第三次', f.pending_during_wait() is False)
    # 任务真跑过之后 next_run 变了，必须能再次打断
    f.config = FakeConfig([task_fn('Restart', offset=-999)])
    check('next_run 变化后重新打断', f.pending_during_wait() is True)
    # 多了一个新到期任务也算变化
    f.config = FakeConfig([task_fn('Restart', offset=-999), task_fn('WantedQuests', offset=-5)])
    check('多一个到期任务时重新打断', f.pending_during_wait() is True)


def test_pending_during_wait_quiet_when_nothing_due():
    f = FakeScript()
    f.config = FakeConfig([])
    check('没有到期任务 -> False', f.pending_during_wait() is False)
    # 上游有时留 None 而不是 []
    f.config = FakeConfig(None)
    check('pending_task 为 None 也不炸', f.pending_during_wait() is False)


def test_wait_until_checks_pending_before_mtime():
    # task_call 的 save() 发生在 start_watching() 之前，mtime 比较看不见这条 pending，
    # 所以必须先查 pending 再查 should_reload
    src = (ROOT / 'script.py').read_text(encoding='utf-8')
    body = code(src.split('def wait_until(self, future):')[1].split('\n    def ')[0])
    check('wait_until 里查了 pending_during_wait', 'pending_during_wait()' in body)
    check('pending 检查在 should_reload 之前',
          body.index('pending_during_wait()') < body.index('should_reload()'))


def test_restart_three_failures_does_not_exit():
    src = (ROOT / 'script.py').read_text(encoding='utf-8')
    block = code(src.split('if failed >= 3:')[1])
    head = block.split('\n            if success:')[0]
    check('连败三次分支里特判了 Restart', "if task == 'Restart':" in head)
    check('Restart 连败会推迟而不是退出',
          "self.config.task_delay(task=task, success=False)" in head)
    check('Restart 连败会清零计数', 'self.failure_record[task] = 0' in head)
    check('Restart 特判在 exit(1) 之前 return/continue',
          head.index("if task == 'Restart':") < head.index('exit(1)'))
    check('其他任务连败仍然照旧退出（不掩盖真 bug）', 'exit(1)' in head)


def test_login_giveup_path_is_not_human_takeover():
    # 登录放弃改抛 GameStuckError：走 script.py:620（通知 + 存截图 + task_call Restart）
    src = (ROOT / 'tasks/Restart/login.py').read_text(encoding='utf-8')
    tail = src.split('Login failed more than 3')[1]
    check('登录放弃不再直接 RequestHumanTakeover', 'raise RequestHumanTakeover' not in tail)
    check('登录放弃抛 GameStuckError', 'raise GameStuckError' in tail)


if __name__ == '__main__':
    for case in [v for k, v in sorted(globals().items()) if k.startswith('test_')]:
        print(case.__name__)
        case()
    print('\n%d failed' % len(FAILS))
    sys.exit(1 if FAILS else 0)
