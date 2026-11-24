# This Python file uses the following encoding: utf-8
"""
YYS-orochi-member-timeout 回归用例。

背景（2026-11-24 实测）：号B 的御魂配的是「队员(member)」模式，要等 号A（队长）开队邀请。
11:00 队长那轮因为好友列表里找不到 号B 直接失败了（No find friend ×4），
队员 12:29 才开始跑，`run_member()` 里没有任何上限，只能靠 device 的 300s 通用看门狗打断：
  GameStuckError ×3（12:34:51 / 12:41:38 / 12:47:37）
  -> script.py 记三次「任务失败」-> Request human takeover -> exit(1) -> 停 8 小时 25 分。

「等不到队长」不是任务失败。改成 90s 自己的超时 + 软跳过（不计 failure_record）+ 15 分钟后再试。
跑法：python tests/test_orochi_member_timeout.py
"""
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tasks.Orochi.script_task as O  # noqa: E402
from tasks.Orochi.script_task import ScriptTask  # noqa: E402

FAILS = []


def check(name, cond):
    if cond:
        print(f'  ok   {name}')
    else:
        FAILS.append(name)
        print(f'  FAIL {name}')


class FakeDevice:
    def __init__(self):
        self.stuck_records = []

    def stuck_record_add(self, name):
        self.stuck_records.append(('add', name))

    def stuck_record_clear(self):
        self.stuck_records.append(('clear', None))


class FakeNotifier:
    def __init__(self):
        self.pushes = []

    def push(self, title=None, content=None):
        self.pushes.append((title, content))


class FakeConfig:
    def __init__(self):
        self.config_name = '号B'   # 真实对象里实例名在 config 上（task 上没有 config_name）
        self.notifier = FakeNotifier()
        self.orochi = SimpleNamespace(
            invite_config=SimpleNamespace(wait_time=timedelta(minutes=2)),
            general_battle_config=SimpleNamespace(),
        )

    def task_delay(self, *args, **kwargs):
        raise AssertionError('run_member 里不该直接改调度，应该由 run() 尾部统一处理')


def make_task(no_leader_seconds=0):
    """只装 run_member 用到的东西，其余全部打桩。"""
    t = ScriptTask.__new__(ScriptTask)
    t.device = FakeDevice()
    t.config = FakeConfig()
    t.MEMBER_NO_LEADER_SECONDS = no_leader_seconds
    t.screenshot = lambda *a, **k: None
    t.appear_then_click = lambda *a, **k: False
    t.appear = lambda *a, **k: True          # 收尾的 while 循环立刻 break
    t.check_then_accept = lambda *a, **k: False
    t.check_take_over_battle = lambda *a, **k: False
    t.is_in_room = lambda: False
    t.exit_room = lambda *a, **k: False
    t.exit_battle = lambda *a, **k: False
    t.goto_page = lambda *a, **k: None
    t.current_count = 0
    t.limit_count = 10
    t.start_time = datetime.now()
    t.limit_time = timedelta(hours=1)
    t.orochi_no_leader = False
    return t


def test_member_gives_up_when_no_leader():
    t = make_task(no_leader_seconds=0)
    result = t.run_member()
    # run_member 正常收尾时返回 True（上游语义），区分靠 orochi_no_leader 标记
    check('等不到队长 -> 标记 orochi_no_leader，而不是靠返回值', t.orochi_no_leader is True)
    check('置了 orochi_no_leader 标记', t.orochi_no_leader is True)
    check('清掉了 BATTLE_STATUS_S stuck record（不给 300s 看门狗算账的机会）',
          ('clear', None) in t.device.stuck_records)
    check('推了一条通知', len(t.config.notifier.pushes) == 1)
    title, content = t.config.notifier.pushes[0]
    check('通知标题点明是队员等不到队长', '队长' in title and '队员' in title)
    check('通知里写清了「不计失败」+「15 分钟后再试」',
          '不计失败' in content and '15' in content)
    check('通知里带上了实例名（取 self.config.config_name）', '<号B>' in content)


def test_member_notify_is_rate_limited():
    # 可能一整天都等不到队长，每 15 分钟推一条会把手机刷爆：每小时最多一条
    t = make_task(no_leader_seconds=0)
    t.run_member()
    t.orochi_no_leader = False
    t.run_member()
    t.orochi_no_leader = False
    t.run_member()
    check('连续三轮只推了一条（节流生效）', len(t.config.notifier.pushes) == 1)
    # 把上次推送时间往前拨一小时，应该能再推
    t.device._orochi_no_leader_notice_at -= timedelta(seconds=t.MEMBER_NOTIFY_INTERVAL + 1)
    t.orochi_no_leader = False
    t.run_member()
    check('过了一小时能再推一条', len(t.config.notifier.pushes) == 2)


def test_in_room_does_not_count_as_waiting():
    """进了房间就要重置计时，不能把正常长时间挂机打本当成「等不到队长」。"""
    t = make_task(no_leader_seconds=0)
    in_room_calls = {'n': 0}

    def is_in_room():
        in_room_calls['n'] += 1
        return in_room_calls['n'] <= 2   # 前两次在房间里，之后不在

    t.is_in_room = is_in_room

    def wait_battle(wait_time=None):
        return False   # 房间等不到开战 -> 正常 break（不是 no-leader 分支）

    t.wait_battle = wait_battle
    result = t.run_member()
    check('房间里等不到开战 -> 走正常 break，不标 no_leader', t.orochi_no_leader is False)
    # 上游 run_member 收尾统一 return True，只有 orochi_no_leader 标记能区分两种情况
    check('房间里正常收尾时 result 与上游一致（True）', result is True)
    check('没推「等不到队长」的通知', len(t.config.notifier.pushes) == 0)


def test_run_tail_soft_skip_reschedules_short():
    # run() 尾部：no_leader 时要「15 分钟后」重试，而且必须 server=False
    # （Orochi 的 server_update=11:00，不关会被推到明天 11:00）
    src = (ROOT / 'tasks/Orochi/script_task.py').read_text(encoding='utf-8')
    body = src.split('def run(self) -> bool:')[1].split('\n    def ')[0]
    tail = body.split('# 下一次运行时间')[1]
    check('run() 尾部先判 orochi_no_leader（run_member 收尾也返回 True）',
          tail.index('if self.orochi_no_leader:') < tail.index('elif success:'))
    check('软跳过用 server=False', 'server=False' in tail.split('if self.orochi_no_leader:')[1][:400])
    check('软跳过带了自定义 target（15 分钟后）',
          'target=datetime.now() + timedelta(minutes=self.MEMBER_RETRY_MINUTES)'
          in tail)
    check('软跳过用 success=True（不会碰 failure_record）',
          "set_next_run('Orochi', finish=True, success=True, server=False" in tail)
    check('正常打完还是 finish=True success=True',
          "set_next_run('Orochi', finish=True, success=True)\n" in tail)
    check('真失败分支还是原来的 success=False',
          "set_next_run('Orochi', finish=False, success=False)" in tail)


def test_no_human_takeover_path():
    src = (ROOT / 'tasks/Orochi/script_task.py').read_text(encoding='utf-8')
    check('Orochi 不再自己抛 RequestHumanTakeover', 'RequestHumanTakeover' not in src)
    check('等待上限不是 300s 看门狗的量级', 0 < O.MEMBER_NO_LEADER_SECONDS <= 120)
    check('重试间隔比 failure_interval(1h) 短', 0 < O.MEMBER_RETRY_MINUTES <= 30)
    check('通知节流 >= 30 分钟', O.MEMBER_NOTIFY_INTERVAL >= 1800)


def test_stuck_record_added_at_start_still():
    # 仍然保留 BATTLE_STATUS_S 的豁免（房间里等队长开战是正常的），只是 90s 就放弃
    t = make_task(no_leader_seconds=0)
    t.run_member()
    check('进入时仍然 add 了 BATTLE_STATUS_S', ('add', 'BATTLE_STATUS_S') in t.device.stuck_records)


if __name__ == '__main__':
    for case in [v for k, v in sorted(globals().items()) if k.startswith('test_')]:
        print(case.__name__)
        case()
    print('\n%d failed' % len(FAILS))
    sys.exit(1 if FAILS else 0)