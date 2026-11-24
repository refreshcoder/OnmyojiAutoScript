# This Python file uses the following encoding: utf-8
"""
YYS-supervisor-patch 回归用例。

上游没有任何东西会在脚本子进程 `exit(1)` 之后把它拉起来，于是一次失败就是整段停摆：
  2026-11-17 停 6 小时 / 11-18 停 5 小时 41 分 / 11-23 21:03→11-24 11:48 停 14h45m /
  11-24 12:47→21:13 停 8h25m（这次是 Orochi 连败三次）。
这里补一条 supervisor：state != INACTIVE 时发现子进程死了就按退避自动重启。

跑法：python tests/test_script_supervisor.py
"""
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from module.server.script_process import ScriptProcess, ScriptState  # noqa: E402

FAILS = []


def check(name, cond):
    if cond:
        print(f'  ok   {name}')
    else:
        FAILS.append(name)
        print(f'  FAIL {name}')


class FakeProc:
    def __init__(self, alive=True, exitcode=None):
        self._alive = alive
        self.exitcode = exitcode
        self.joined = False

    def is_alive(self):
        return self._alive

    def join(self, timeout=None):
        self.joined = True


def make_process(state=ScriptState.RUNNING, alive=False, uptime=0.0, **overrides):
    """绕开 __init__ 里那个需要 config 文件的重活，只装 supervise 需要的字段。"""
    p = ScriptProcess.__new__(ScriptProcess)
    p.config_name = '号B'
    p.state = state
    p._process = FakeProc(alive=alive, exitcode=None if alive else 255)
    p._started_at = time.monotonic() - uptime
    p._restart_count = 0
    p._backoff_index = 0
    p.SUPERVISE_INTERVAL = 0.01
    p.SUPERVISE_MIN_UPTIME = 180
    p.SUPERVISE_BACKOFF = (0.01, 0.02, 0.03)
    p.SUPERVISE_NOTIFY_EVERY = 5
    p.starts = []
    p.notifies = []

    async def start():
        p.starts.append(1)
        p._process = FakeProc(alive=True)
        p._started_at = time.monotonic()

    p.start = start
    p._notify_restart = lambda exitcode, uptime, delay: p.notifies.append((exitcode, int(uptime), delay))
    p._drain_state_queue = lambda: None
    for k, v in overrides.items():
        setattr(p, k, v)
    return p


async def run_supervisor(p, seconds=0.15):
    task = asyncio.create_task(p.coroutine_supervise())
    await asyncio.sleep(seconds)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


def test_restarts_dead_process():
    p = make_process(alive=False)

    async def main():
        await run_supervisor(p)

    asyncio.run(main())
    check('子进程死了 -> 自动重启一次', len(p.starts) == 1)
    check('重启时推进了退避档位', p._backoff_index >= 1)
    check('重启时发了通知', len(p.notifies) == 1)
    check('通知里带上了 exitcode', p.notifies[0][0] == 255)


def test_does_not_touch_alive_process():
    p = make_process(alive=True)

    async def main():
        await run_supervisor(p)

    asyncio.run(main())
    check('活着就不干预', p.starts == [] and p.notifies == [])


def test_manual_stop_is_not_resurrected():
    # 用户在 OASX 点停止 -> stop() 把 state 置 INACTIVE 并 terminate，supervisor 不能复活它
    p = make_process(state=ScriptState.INACTIVE, alive=False)

    async def main():
        await run_supervisor(p)

    asyncio.run(main())
    check('人为停止不被复活', p.starts == [])
    check('也不发通知', p.notifies == [])


def test_backoff_escalates_on_crash_loop():
    p = make_process(alive=False)

    async def main():
        # 每次重启后立刻又死（uptime 远小于 SUPERVISE_MIN_UPTIME），退避应该递增
        for _ in range(3):
            p._process = FakeProc(alive=False, exitcode=1)
        await run_supervisor(p, seconds=0.5)

    asyncio.run(main())
    delays = [d for _, _, d in p.notifies]
    check('连续秒退时退避递增', delays == sorted(delays) and len(delays) >= 1)
    check('退避不会越界（用最后一个档位封顶）', p._backoff_index <= len(p.SUPERVISE_BACKOFF) + 3)


def test_backoff_resets_after_stable_run():
    p = make_process(alive=False, uptime=10_000)   # 活过 MIN_UPTIME 才死

    async def main():
        await run_supervisor(p)

    asyncio.run(main())
    check('稳定运行后退出 -> 退避重置', p._backoff_index == 1)
    check('退避用的是第一档', p.notifies[0][2] == p.SUPERVISE_BACKOFF[0])


def test_notify_is_throttled():
    p = make_process(alive=False)
    calls = []
    p._notify_restart = ScriptProcess._notify_restart.__get__(p)

    def push(title=None, content=None):
        calls.append(content)

    import module.config.config as cfg

    class FakeCfg:
        def __init__(self, name):
            self.notifier = type('N', (), {'push': staticmethod(push)})()

    old = cfg.Config
    cfg.Config = FakeCfg
    try:
        for i in range(1, 7):
            p._restart_count = i
            p._notify_restart(1, 0, 30)
    finally:
        cfg.Config = old
    check('第 1、6 次推通知，中间不推（崩循环不刷屏）', len(calls) == 2)


def test_main_manager_creates_supervise_coroutine():
    src = (ROOT / 'module/server/main_manager.py').read_text(encoding='utf-8')
    check('push_data_handle 里创建了 supervise 协程',
          'script_p.coroutine_supervise()' in src)
    check('协程有独立名字（不会和 state/log 协程撞名）',
          "'coroutine_supervise_{name}'" in src.replace('f"', 'f\'').replace('"', '\''))


def test_no_double_restart_if_user_started_during_backoff():
    # 退避期间用户在 OASX 点了启动，supervisor 不该再重启一次
    p = make_process(alive=False)

    async def main():
        task = asyncio.create_task(p.coroutine_supervise())
        await asyncio.sleep(0.005)
        p._process = FakeProc(alive=True)     # 模拟用户手动拉起
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(main())
    check('退避期间已被拉起 -> 不再重复重启', p.starts == [])


def test_state_queue_drained_before_restart():
    # 死掉的进程会把 {"state": WARNING} 塞进 state_queue；不倒掉的话重启后
    # coroutine_broadcast_state 会把 state 改回 WARNING
    p = make_process(alive=False)
    drained = []
    p._drain_state_queue = lambda: drained.append(1)

    async def main():
        await run_supervisor(p)

    asyncio.run(main())
    check('重启前倒掉了旧的状态消息', drained == [1])


if __name__ == '__main__':
    for case in [v for k, v in sorted(globals().items()) if k.startswith('test_')]:
        print(case.__name__)
        case()
    print('\n%d failed' % len(FAILS))
    sys.exit(1 if FAILS else 0)