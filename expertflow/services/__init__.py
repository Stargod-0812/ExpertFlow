"""Service 组合入口：按业务域拆分的 Mixin 在此组装成完整服务类。

每个命令方法仍各自持有一个 SQLite 写事务，HTTP 层无法绕过授权与状态机——
拆分只改变代码组织方式，不改变任何业务行为。按需阅读路径：
入驻/账号 → onboarding，项目/导入 → projects，领取/提交 → work，
审核/申诉/仲裁 → quality，结算 → settlement，指标/导出 → analytics，附件/集成 → assets。
"""
from __future__ import annotations
from pathlib import Path
from ..db import Database
from .common import DOMAINS,TASK_TYPES,DEMO_USERS,DEMO_PASSWORD
from .onboarding import OnboardingMixin
from .projects import ProjectsMixin
from .work import WorkMixin
from .quality import QualityMixin
from .settlement import SettlementMixin
from .analytics import AnalyticsMixin
from .assets import AssetsMixin

class Service(OnboardingMixin,ProjectsMixin,WorkMixin,QualityMixin,SettlementMixin,AnalyticsMixin,AssetsMixin):
    def __init__(self,data_dir:Path,mode='demo'):
        self.data_dir=Path(data_dir);self.data_dir.mkdir(parents=True,exist_ok=True)
        self.mode=mode;self.db=Database(self.data_dir/'expertflow.sqlite3')
        self.uploads=self.data_dir/'attachments';self.uploads.mkdir(exist_ok=True)
        self._bootstrap()

__all__=['Service','DOMAINS','TASK_TYPES','DEMO_USERS','DEMO_PASSWORD']
