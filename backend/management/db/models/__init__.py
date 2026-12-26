# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Register every domain table on the shared SQLAlchemy metadata."""

from management.db.schema.base import (
    PROTOCOL_GRPC,
    PROTOCOL_HTTP_JSON,
    PROTOCOL_JSONRPC,
    _INGROUP_PERMISSION_DOC,
    _MCP_NAME_DOC,
    _PRIMARY_KEY_DOC,
    _PUBLISHER_TENANT_ID_DOC,
    _PUBLISHER_USER_ID_DOC,
    _TENANT_ID_DOC,
)
from management.db.evolution.models import EvolutionAttempt, EvolutionCandidate, EvolutionTask
from infrastructure.rdb.base import SCHEMA, SimpleTableBase, TableBase
from infrastructure.rdb.conversation_record import ConversationRecord, ConversationMessage, ConversationMessageUnit
from infrastructure.rdb.conversation_source import ConversationSourceImage, ConversationSourceSearch
from management.db.conversation.models import ConversationShare, ConversationShareAsset
from infrastructure.rdb.automation_ownership import AgentAutomationTask, AgentAutomationRun
from infrastructure.rdb.automation_proposal import AgentAutomationProposal
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.model_monitoring import ModelMonitoringRecord
from management.db.tool.models import ToolDisplayText
from infrastructure.rdb.mcp_execution_records import ToolInfo, ToolInstance
from management.db.tool.models import OuterApiService, OuterApiTool
from infrastructure.rdb.agent_record import AgentInfo, AgentRelation, AgentVersion
from management.db.agent.models import AgentRepository
from infrastructure.rdb.knowledge_search_records import KnowledgeRecord
from infrastructure.rdb.knowledge_storage_record import KnowledgeStorageObject
from infrastructure.rdb.knowledge_file_record import KnowledgeFileLifecycle
from infrastructure.rdb.tenant_config_record import TenantConfig
from management.db.memory.models import (
    MemoryUserConfig,
    MemoryRecord,
    MemoryLongTermVersion,
    MemoryRetrievalHit,
    MemoryDreamingAudit,
    MemoryDreamingDecision,
    MemoryDreamingSchedule,
    MemoryProviderConfig,
    MemoryProviderConfigParam,
    MemoryExternalIngestEventLog,
)
from infrastructure.rdb.mcp_execution_records import McpRecord, McpMarketRecord
from management.db.mcp.models import McpCommunityRecord
from infrastructure.rdb.account_record import RolePermission, TenantGroupInfo, TenantGroupUser, UserOAuthAccount, UserTenant
from management.db.identity.models import (
    PartnerMappingId,
    TenantInvitationCode,
    TenantInvitationRecord,
    Role as Role,
)
from infrastructure.rdb.credential_records import UserTokenInfo, UserCasSession
from infrastructure.rdb.token_usage import UserTokenUsageLog
from infrastructure.rdb.skill_execution_records import SkillRepository, SkillInfo, SkillToolRelation, SkillInstance
from management.db.a2a.models import A2ANacosConfig, A2AArtifact
from infrastructure.rdb.a2a_execution_records import A2AExternalAgent, A2AExternalAgentRelation, A2AServerAgent
from infrastructure.rdb.a2a_task_records import A2ATask, A2AMessage
from management.db.evaluation.models import (
    EvaluationSet,
    EvaluationSetCase,
    EvaluationAnnotationSchema,
    EvaluationAnnotation,
)
from infrastructure.rdb.evaluation_ownership import Evaluator
from management.db.notification.models import Notification, NotificationReceiver
from infrastructure.rdb.tag_records import (
    TagBucket,
    TagBucketResourceType,
    TagDefinition,
    TagValue,
    ResourceTagAssignment,
)
from management.db.tag.models import DocumentTagProjection

from infrastructure.rdb.evaluation_ownership import AgentEvaluation, AgentEvaluationCase

from infrastructure.rdb.resource_review_model import ResourceReview
from infrastructure.rdb.account_record import UserAccount

from infrastructure.rdb.trajectory.models import TrajectoryExecution, TrajectoryStatistics
from infrastructure.rdb.trajectory.models import TrajectoryStep as TrajectoryStep
from infrastructure.rdb.trajectory.models import TrajectoryStepReplica as TrajectoryStepReplica
from infrastructure.rdb.resource_grants import ResourceGrant
