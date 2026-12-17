# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from sqlalchemy import (
    TIMESTAMP, BigInteger, Boolean, Column, Index, Integer, Sequence, String, Text, cast, func, literal_column, text,
)
from sqlalchemy.dialects.postgresql import JSONB

from infrastructure.rdb.base import SCHEMA, TableBase


class ConversationRecord(TableBase):
    """
    Overall information table for Q&A conversations
    """
    __tablename__ = "conversation_record_t"
    __table_args__ = {"schema": SCHEMA}

    conversation_id = Column(Integer, Sequence(
        "conversation_record_t_conversation_id_seq", schema=SCHEMA), primary_key=True, nullable=False)
    conversation_title = Column(String(100), doc="Conversation title")
    online_evolution_enabled = Column(
        Boolean, nullable=False, server_default=text("false"),
        comment="Owner opt-in to analyze future business replies in this conversation",
    )
    online_evolution_epoch = Column(
        Integer, nullable=False, server_default=text("0"),
        comment="Consent epoch incremented for each actual change of the online switch",
    )
    title_version = Column(
        Integer, nullable=False, server_default=text("0"),
        comment="Monotonic title revision; every stored rename advances it independently of activity",
    )
    last_activity_time = Column(
        TIMESTAMP(timezone=False), nullable=True,
        comment="Last committed visible message activity as a UTC timestamp; NULL falls back to conversation creation",
    )
    agent_id = Column(Integer, doc="Agent ID used by the latest run in this conversation")
    target = Column(JSONB, nullable=True,
                    comment="Creator operation target: type agent or skill and positive resource id; NULL before creation")
    chat_mode = Column(
        String(16),
        nullable=False,
        server_default=text("'execution'"),
        doc="UI chat mode for the conversation: 'planning' or 'execution'",
    )
    knowledge_scope = Column(
        JSONB,
        nullable=True,
        doc="Conversation-scoped desired policy for local and AIDP knowledge retrieval",
    )
    runtime_metadata = Column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        doc="Conversation-scoped runtime metadata available to agent runs",
    )
    runtime_metadata_version = Column(
        Integer,
        nullable=False,
        server_default=text("0"),
        doc="Monotonic version of conversation runtime metadata",
    )
    workbench_config = Column(
        JSONB,
        nullable=True,
        doc="Canonical schema-v3 Workbench conversation declaration",
    )
    workbench_pinned_at = Column(
        TIMESTAMP(timezone=False), nullable=True,
        comment="Personal Workbench pin time as a UTC timestamp; NULL means unpinned; independent of conversation activity",
    )
    workbench_config_version = Column(
        Integer,
        nullable=False,
        server_default=text("0"),
        doc="Monotonic version of the canonical Workbench declaration",
    )

    selected_model_id = Column(Integer, nullable=True, comment="Root model selected for this Agent conversation; NULL inherits the Agent default.")
    model_parameter_preferences = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"),
        comment="Explicit parameter preferences keyed by outlet ID; no credentials or default-value copies.")


class ConversationMessage(TableBase):
    """
    Holds the specific response message content in the conversation
    """
    __tablename__ = "conversation_message_t"
    __table_args__ = {"schema": SCHEMA}

    message_id = Column(Integer, Sequence(
        "conversation_message_t_message_id_seq", schema=SCHEMA), primary_key=True, nullable=False)
    conversation_id = Column(
        Integer, doc="Formal foreign key used to associate with the conversation")
    message_index = Column(
        Integer, doc="Sequence number for frontend display sorting")
    message_role = Column(
        String(30), doc="The role sending the message, such as system, assistant, user")
    message_source = Column(
        String(16), nullable=False, server_default=text("'CHAT'"),
        comment="Trusted message origin: CHAT consumes the ordinary user-turn quota; AUTOMATION is exempt",
    )
    message_content = Column(String, doc="The complete content of the message")
    minio_files = Column(
        String, doc="Images or documents uploaded by the user on the chat page, stored as a list")
    opinion_comment = Column(
        Text, nullable=True,
        comment="Private optional comment accompanying the current owner rating",
    )
    feedback_revision = Column(
        Integer, nullable=False, server_default=text("0"),
        comment="Revision identifying the feedback reviewed during case import",
    )
    reply_revision = Column(
        Integer, nullable=False, server_default=text("1"),
        comment="Version of the persisted assistant response independent of feedback",
    )
    source_run_id = Column(
        String(32), nullable=True,
        comment="AgentOS root run that produced the reply, absent on legacy and copied messages",
    )
    source_user_message_id = Column(
        Integer, nullable=True,
        comment="User input authorized for the original run including regenerated responses",
    )
    opinion_flag = Column(String(
        1), doc="User evaluation of the conversation. Enumeration value \"Y\" represents a positive review, \"N\" represents a negative review")
    status = Column(
        String(30), default='completed',
        doc="Lifecycle status: pending / streaming / completed / failed / stopped")
    streaming_owner = Column(String(16), doc="Service responsible for terminal repair of the streaming assistant.")


class ConversationMessageUnit(TableBase):
    """
    Holds the agent's output content in each message
    """
    __tablename__ = "conversation_message_unit_t"
    __table_args__ = (
        Index("idx_message_unit_message_id_unit_id", "message_id", "unit_id"),
        {"schema": SCHEMA},
    )

    unit_id = Column(Integer, Sequence("conversation_message_unit_t_unit_id_seq",
                     schema=SCHEMA), primary_key=True, nullable=False)
    message_id = Column(
        Integer, doc="Formal foreign key used to associate with the message")
    conversation_id = Column(
        Integer, doc="Formal foreign key used to associate with the conversation")
    unit_index = Column(
        Integer, doc="Sequence number for frontend display sorting")
    unit_type = Column(String(100), doc="Type of the smallest answer unit")
    unit_content = Column(
        String, doc="Complete content of the smallest reply unit")
    unit_status = Column(
        String(30), default='completed',
        doc="Lifecycle status: streaming (still aggregating) or completed (fully persisted)")
    tool_call_id = Column(
        String(36), doc="Unique ID of the originating tool invocation. Used to attribute side-channel units to the correct tool call when multiple calls run in parallel.")
    invocation_id = Column(
        String(36), doc="Identifies which sub-agent invocation produced this unit. Used by the frontend history adapter to route deep-thinking / reasoning chunks into the correct nested sub-agent card.")


def conversation_history_turn_key():
    """Group even user and odd assistant positions and preserve unpositioned legacy rows."""
    return func.coalesce(
        cast(ConversationMessage.message_index.op(">>")(literal_column("1")), BigInteger),
        cast(literal_column("2147483648"), BigInteger) + ConversationMessage.message_id,
    )


Index(
    "idx_conversation_message_history_turn", ConversationMessage.conversation_id,
    conversation_history_turn_key(), postgresql_where=text("delete_flag = 'N'"),
)

Index(
    "idx_conversation_message_question_turn", ConversationMessage.conversation_id,
    conversation_history_turn_key().desc(), ConversationMessage.message_id,
    postgresql_where=text("delete_flag = 'N' AND message_role = 'user'"),
)
