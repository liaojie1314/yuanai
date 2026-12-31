"""治理指标兼容导出；实例统一在 core.metrics 注册。"""

from app.core.metrics import (
    GOV_AUDIT_EVENTS_TOTAL as GOV_AUDIT_EVENTS_TOTAL,
)
from app.core.metrics import (
    GOV_BUDGET_BLOCKS_TOTAL as GOV_BUDGET_BLOCKS_TOTAL,
)
from app.core.metrics import (
    GOV_DLQ_TOTAL as GOV_DLQ_TOTAL,
)
from app.core.metrics import (
    GOV_KILL_SWITCH_ACTIONS_TOTAL as GOV_KILL_SWITCH_ACTIONS_TOTAL,
)
from app.core.metrics import (
    GOV_POLICY_DENIES_TOTAL as GOV_POLICY_DENIES_TOTAL,
)
from app.core.metrics import (
    GOV_RATE_LIMITED_TOTAL as GOV_RATE_LIMITED_TOTAL,
)
from app.core.metrics import (
    GOV_REDACTION_DROPPED_TOTAL as GOV_REDACTION_DROPPED_TOTAL,
)
