# This Python file uses the following encoding: utf-8
# @author runhey
# 脚本进程
# github https://github.com/runhey
import sys, os
import signal
import multiprocessing
import time
from asyncio import QueueEmpty, CancelledError, sleep
from enum import Enum

from module.logger import logger
from module.server.config_manager import ConfigManager
from module.server.script_websocket import ScriptWSManager


class ScriptState(int, Enum):
    INACTIVE = 0
    RUNNING = 1
    WARNING = 2
    UPDATING = 3


class ScriptProcess(ScriptWSManager):
    # YYS-supervisor-patch: 子进程退出后自动拉起（详见 coroutine_supervise）
    SUPERVISE_INTERVAL = 5          # 多久检查一次子进程是否还活着
    SUPERVISE_MIN_UPTIME = 180      # 活过这么久算「稳定」，重置退避
    SUPERVISE_BACKOFF = (30, 60, 120, 300, 600)   # 连续秒退时的等待，封顶 10 分钟
    SUPERVISE_NOTIFY_EVERY = 5      # 第 1、6、11… 次自动重启推一条通知，避免崩循环刷屏

    def __init__(self, config_name: str) -> None:
        super().__init__()
        if config_name not in ConfigManager.all_script_files():
            raise FileNotFoundError(f'{config_name}.json not found')
        self.config_name = config_name  # config_name
        self.log_pipe_out, self.log_pipe_in = multiprocessing.Pipe(False)
        self.state_queue = multiprocessing.Queue()
        self.state: ScriptState = ScriptState.INACTIVE
        self._process = None
        self._started_at = None      # 本代子进程的启动时间（monotonic）
        self._restart_count = 0      # 自动重启累计次数
        self._backoff_index = 0      # 当前退避档位

    async def start(self):
        self.state = ScriptState.RUNNING
        await self.broadcast_state({"state": self.state})
        if self._process:
            logger.warning(f'Script {self.config_name} is initialized')
        if self._process and self._process.is_alive():
            logger.warning(f'Script {self.config_name} is already running and first stop it')
            await self.stop()
        self._process = multiprocessing.Process(target=func,
                                                args=(self.config_name, self.state_queue, self.log_pipe_in,),
                                                name=self.config_name,
                                                daemon=True
                                                )
        self._process.start()
        self._started_at = time.monotonic()

    async def stop(self):
        self.state = ScriptState.INACTIVE
        await self.broadcast_state({"state": self.state})
        if self._process is None:
            logger.warning(f'Script {self.config_name} process is removed')
            return
        if not self._process.is_alive():
            logger.warning(f'Script {self.config_name} is not running')
            return
        self._process.terminate()
        self._process.join(timeout=0.7)
        if self._process.is_alive():
            logger.error(f'Script {self.config_name} subprocess terminate failed')
            self._process.kill()
        self._process = None

    async def coroutine_supervise(self):
        """
        YYS-supervisor-patch: 子进程非人为退出时自动拉起。

        子进程里 script.py 有多条 `exit(1)` 死路（ScriptError / RequestHumanTakeover /
        未知异常 / 任务连败三次）。上游没有任何东西会把它拉起来，于是一次失败就变成
        整段停摆，只能等人手动点：2026-11-17 停 6 小时、11-18 停 5 小时 41 分、
        11-23 21:03 -> 11-24 11:48 停 14 小时 45 分、11-24 12:47 -> 21:13 停 8 小时 25 分。

        行为：
        * 只在 state != INACTIVE 时管。用户在 OASX 点停止（stop() 会把 state 置 INACTIVE
          并 terminate）不会被复活；
        * 子进程活过 SUPERVISE_MIN_UPTIME 再死 → 退避重置，30s 后重启；
          连续秒退则按 30/60/120/300/600 递增，封顶 10 分钟，不清零不放弃；
        * 第 1、6、11… 次自动重启推一条通知（崩循环时不刷屏）。
        """
        try:
            while 1:
                await sleep(self.SUPERVISE_INTERVAL)
                if self.state == ScriptState.INACTIVE:
                    # 人为停止，不要复活
                    continue
                if self._process is None or self._process.is_alive():
                    continue

                exitcode = self._process.exitcode
                uptime = time.monotonic() - (self._started_at or time.monotonic())
                if uptime >= self.SUPERVISE_MIN_UPTIME:
                    self._backoff_index = 0
                delay = self.SUPERVISE_BACKOFF[min(self._backoff_index, len(self.SUPERVISE_BACKOFF) - 1)]
                self._backoff_index += 1
                self._restart_count += 1

                logger.critical(
                    f'Script {self.config_name} process exited (code={exitcode}, uptime={int(uptime)}s), '
                    f'auto restart in {delay}s (#{self._restart_count})')
                self._notify_restart(exitcode, uptime, delay)
                try:
                    self._process.join(timeout=1)
                except Exception:
                    pass
                # 死掉的进程可能刚把 WARNING 塞进 state_queue，先倒掉，
                # 否则重启后 state 会被这条旧消息改回 WARNING
                self._drain_state_queue()

                await sleep(delay)

                if self.state == ScriptState.INACTIVE:
                    # 退避期间用户点了停止
                    continue
                if self._process is not None and self._process.is_alive():
                    # 退避期间已经被拉起来了（用户在 OASX 点了启动），不要重复重启
                    continue
                logger.info(f'Auto restarting script {self.config_name}')
                self._process = None
                await self.start()
        except CancelledError:
            logger.warning(f'{self.config_name} supervise coroutine is cancelled')
            return

    def _drain_state_queue(self):
        while not self.state_queue.empty():
            try:
                self.state_queue.get_nowait()
            except Exception:
                break

    def _notify_restart(self, exitcode, uptime, delay):
        if (self._restart_count - 1) % self.SUPERVISE_NOTIFY_EVERY != 0:
            return
        try:
            from module.config.config import Config
            Config(self.config_name).notifier.push(
                title=f'{self.config_name} 脚本进程退出',
                content=f'<{self.config_name}> 脚本进程异常退出（exitcode={exitcode}，'
                        f'已运行 {int(uptime)} 秒），{delay} 秒后自动重启。'
                        f'累计自动重启 {self._restart_count} 次（每 {self.SUPERVISE_NOTIFY_EVERY} 次提醒一条）。')
        except Exception as e:
            logger.warning(f'Notify restart failed: {e}')

    async def coroutine_broadcast_state(self):
        try:
            while 1:
                if self.state == ScriptState.INACTIVE:
                    await sleep(1)
                    continue
                await sleep(0.1)
                try:
                    if self.state_queue.empty():
                        await sleep(1)
                        continue
                    data = self.state_queue.get_nowait()
                    if not data:
                        await sleep(0.5)
                        continue
                    if 'state' in data and data['state'] == ScriptState.WARNING:
                        self.state = ScriptState.WARNING
                    await self.broadcast_state(data)
                except QueueEmpty as e:
                    logger.warning(f'QueueEmpty: {e}')
                    await sleep(0.5)
                    continue
                except Exception as e:
                    logger.error(f'Error: {e}')
                    continue
        except CancelledError as e:
            logger.warning(f'{self.config_name} state coroutine is cancelled')
            return

    async def coroutine_broadcast_log(self):
        try:
            while 1:
                if self.state == ScriptState.INACTIVE:
                    await sleep(1)
                    continue
                await sleep(0.05)
                try:
                    if not self.log_pipe_out.poll():
                        await sleep(0.3)
                        continue
                    log = self.log_pipe_out.recv()
                    if not log:
                        await sleep(0.5)
                        continue
                    await self.broadcast_log(log)
                except EOFError as e:
                    await sleep(0.5)
                    logger.warning(f'EOFError: {e}')
                    continue
                except Exception as e:
                    logger.error(f'Log Error: {e}')
                    continue
        except CancelledError as e:
            logger.warning(f'{self.config_name} log coroutine is cancelled')
            return


def func(config: str, state_queue: multiprocessing.Queue, log_pipe_in) -> None:
    # YYS-sigleak-patch: 断掉从父进程继承来的 asyncio signal wakeup fd。
    # 否则本进程收到 SIGTERM 时，CPython 会把信号号写进父进程事件循环的 socketpair，
    # 父进程（uvicorn）误以为自己收到 SIGTERM → 整个容器优雅退出并重启。
    try:
        signal.set_wakeup_fd(-1)
    except (ValueError, OSError):
        pass

    def signal_handler(signum, frame):
        logger.info(f'Script {config} received signal {signum}, exiting gracefully')
        log_pipe_in.close()
        state_queue.close()
        sys.exit(0)

    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    def start_log() -> None:
        try:
            from module.logger import set_file_logger, set_func_logger
            set_file_logger(name=config)
            set_func_logger(log_pipe_in.send)
        except Exception as e:
            logger.exception(f'Start log error')
            logger.error(f'Error: {e}')
            raise
    start_log()
    import time
    try:
        # while 1:
        #     time.sleep(1)
        #     logger.info(f'Script {config} is running')
        #     state_queue.put({"state": ScriptState.RUNNING})
        from script import Script
        script = Script(config_name=config)
        script.state_queue = state_queue
        script.loop()
    except SystemExit as e:
        logger.info(f'Script {config} process exit')
        logger.error(f'Error: {e}')
        state_queue.put({"state": ScriptState.WARNING})
        time.sleep(0.1)
        exit(-1)
    except Exception as e:
        logger.exception(f'Run script {config} error')
        logger.error(f'Error: {e}')
        raise


if __name__ == '__main__':
    p = ScriptProcess('oas1')
    p.start()
    from time import sleep
    sleep(10)
    logger.info(p._process.exitcode)


