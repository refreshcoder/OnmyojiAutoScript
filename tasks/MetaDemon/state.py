# This Python file uses the following encoding: utf-8
"""
超鬼王每日计数状态（跨任务运行持久化）。

存放在 config/meta_demon_state_<账号>.json，与用户配置文件分开，
避免 GUI/配置同步覆盖运行时计数。按“服务器日”（每天 09:00 刷新）自动重置。
"""
import json
from datetime import datetime, timedelta
from pathlib import Path

from filelock import FileLock

from module.logger import logger


def server_day(now: datetime = None) -> str:
    """服务器日：09:00 之前算前一天"""
    now = now or datetime.now()
    if now.hour < 9:
        now = now - timedelta(days=1)
    return now.strftime('%Y-%m-%d')


class MetaDemonState:
    """
    持久化两类每日计数：
      - share_runs  : 「只召唤并分享」模式当天成功分享的次数
      - demons_killed: 打手模式当天打掉的鬼王数量
    """

    def __init__(self, config_name: str):
        self.path = Path.cwd() / 'config' / f'meta_demon_state_{config_name}.json'
        self.lock_path = Path(str(self.path) + '.lock')
        self.data = self._load()

    # -------------------------------------------------------------------------------------------------------------
    def _load(self) -> dict:
        data = {'date': '', 'share_runs': 0, 'demons_killed': 0}
        try:
            if self.path.exists():
                with open(self.path, 'r', encoding='utf-8') as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data.update(loaded)
        except Exception as e:
            logger.warning(f'MetaDemonState load failed: {e}')
        # 跨天重置
        if data.get('date') != server_day():
            data['date'] = server_day()
            data['share_runs'] = 0
            data['demons_killed'] = 0
        return data

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with FileLock(self.lock_path, timeout=10):
                tmp = str(self.path) + '.tmp'
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(self.data, f, ensure_ascii=False, indent=1)
                Path(tmp).replace(self.path)
        except Exception as e:
            logger.warning(f'MetaDemonState save failed: {e}')

    def _incr(self, key: str, n: int = 1):
        self.data[key] = int(self.data.get(key, 0)) + n
        self._save()

    # -------------------------------------------------------------------------------------------------------------
    @property
    def share_runs(self) -> int:
        return int(self.data.get('share_runs', 0))

    @property
    def demons_killed(self) -> int:
        return int(self.data.get('demons_killed', 0))

    def incr_share_runs(self, n: int = 1):
        self._incr('share_runs', n)
        logger.info(f'MetaDemon state: share_runs today = {self.share_runs}')

    def incr_demons_killed(self, n: int = 1):
        self._incr('demons_killed', n)
        logger.info(f'MetaDemon state: demons_killed today = {self.demons_killed}')


if __name__ == '__main__':
    s = MetaDemonState('oas1')
    print(s.data)
