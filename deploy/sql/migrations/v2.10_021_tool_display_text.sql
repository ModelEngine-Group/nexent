-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Tool display text: human-facing names and descriptions, isolated from model-facing text.
-- Global seed rows (tool_name) serve built-in local tools across all tenants; tenant-level
-- rows (tool_id) store MCP manual edits and captured protocol titles. Exactly one of
-- tool_id / tool_name is non-null per row (enforced by the service layer and idempotent SQL).
CREATE TABLE IF NOT EXISTS nexent.ag_tool_display_text_t (
    tool_display_text_id SERIAL PRIMARY KEY NOT NULL,
    tool_id INTEGER,
    tool_name VARCHAR(100),
    locale VARCHAR(10) NOT NULL,
    display_name VARCHAR(100),
    display_description VARCHAR(500),
    name_source VARCHAR(30),
    description_source VARCHAR(30),
    create_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    update_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    created_by VARCHAR(100),
    updated_by VARCHAR(100),
    delete_flag VARCHAR(1) DEFAULT 'N'
);

COMMENT ON COLUMN nexent.ag_tool_display_text_t.tool_display_text_id IS 'Technical primary key, auto-increment';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.tool_id IS 'Logical reference to ag_tool_info_t.tool_id for tenant-level manual/protocol rows; null for global seed rows. Exactly one of tool_id/tool_name is non-null';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.tool_name IS 'Tool identifier for global seed rows (built-in local tools, matched by name, not tenant-bound); null for tenant-level rows. Exactly one of tool_id/tool_name is non-null';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.locale IS 'Display locale, limited to zh or en in this release';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.display_name IS 'Human-facing display name; null means not provided and the reader falls back';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.display_description IS 'Human-facing display description (max 500 chars); null means not provided and the reader falls back';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.name_source IS 'Origin of the display name: manual (user edit), seed (built-in migration seed), protocol (captured MCP title); null when no name is stored';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.description_source IS 'Origin of the display description: manual (user edit) or seed (built-in migration seed); null when no description is stored. Protocol titles never set a description';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.create_time IS 'Creation time';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.update_time IS 'Last update time';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.created_by IS 'Creating user or system actor';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.updated_by IS 'Last updating user or system actor';
COMMENT ON COLUMN nexent.ag_tool_display_text_t.delete_flag IS 'Soft-delete marker, Y/N, default N';

-- Business indexes are non-unique per repository policy; active-row uniqueness is enforced
-- by the service layer (advisory lock) and the idempotent seed insert below.
CREATE INDEX IF NOT EXISTS idx_tool_display_text_tool_locale_active
    ON nexent.ag_tool_display_text_t (tool_id, locale, delete_flag);
CREATE INDEX IF NOT EXISTS idx_tool_display_text_name_locale_active
    ON nexent.ag_tool_display_text_t (tool_name, locale, delete_flag);

-- Built-in tool display seeds (zh/en names and descriptions). Idempotent: re-running the
-- migration inserts only rows whose (tool_name, locale) active row is still missing.
INSERT INTO nexent.ag_tool_display_text_t
    (tool_name, locale, display_name, display_description, name_source, description_source, created_by, updated_by)
SELECT v.tool_name, v.locale, v.display_name, v.display_description, 'seed', 'seed', 'system', 'system'
FROM (VALUES
    ('aidp_search', 'zh', 'AIDP 知识库检索', '按向量、全文、图谱或组合方式检索 AIDP 知识库，返回可引用的文本、表格和图片结果。'),
    ('aidp_search', 'en', 'AIDP Knowledge Search', 'Search AIDP knowledge bases with vector, full-text, graph or combined retrieval and return citable text, tables and images.'),
    ('analyze_audio', 'zh', '音频理解', '使用视频理解模型根据你的问题理解音频，返回音频分析结果。'),
    ('analyze_audio', 'en', 'Analyze Audio', 'Understand audio with the configured video understanding model and return analysis results for your question.'),
    ('analyze_image', 'zh', '图像理解', '使用图片理解模型根据你的提示词理解图像，返回图像描述。'),
    ('analyze_image', 'en', 'Analyze Image', 'Understand images with the configured image understanding model and return descriptions based on your prompt.'),
    ('analyze_text_file', 'zh', '文本文件分析', '从文本文件提取内容，并根据你的问题使用大语言模型进行分析。'),
    ('analyze_text_file', 'en', 'Analyze Text File', 'Extract content from text files and analyze it with a large language model based on your question.'),
    ('analyze_video', 'zh', '视频理解', '使用视频理解模型根据你的问题理解视频，返回视频分析结果。'),
    ('analyze_video', 'en', 'Analyze Video', 'Understand video with the configured video understanding model and return analysis results for your question.'),
    ('create_directory', 'zh', '创建目录', '在工作区创建目录；目标目录已存在时保持原状。'),
    ('create_directory', 'en', 'Create Directory', 'Create a workspace directory; an existing directory is left unchanged.'),
    ('create_file', 'zh', '创建文件', '在工作区创建文件并写入内容；父目录不存在时自动创建。'),
    ('create_file', 'en', 'Create File', 'Create a workspace file and write content to it; missing parent directories are created automatically.'),
    ('datamate_search', 'zh', 'DataMate 知识库检索', '在 DataMate 知识库中搜索，返回与你的查询最相关的结果。'),
    ('datamate_search', 'en', 'DataMate Knowledge Search', 'Search the DataMate knowledge base and return the most relevant results for your query.'),
    ('deepseek_search', 'zh', 'DeepSeek 网页搜索', '使用 DeepSeek 检索公开网页，获取实时信息并返回可引用的来源。'),
    ('deepseek_search', 'en', 'DeepSeek Web Search', 'Search public webpages with DeepSeek for current information and return citable sources.'),
    ('delete_directory', 'zh', '删除目录', '永久删除工作区目录及其全部内容，此操作不可恢复。'),
    ('delete_directory', 'en', 'Delete Directory', 'Permanently delete a workspace directory and all its contents. This cannot be undone.'),
    ('delete_file', 'zh', '删除文件', '删除单个工作区文件。此操作不可恢复，也不会删除目录。'),
    ('delete_file', 'en', 'Delete File', 'Delete one workspace file. This cannot be undone and does not delete directories.'),
    ('dify_search', 'zh', 'Dify 知识库检索', '在 Dify 知识库中搜索，返回与你的查询最相关的结果。'),
    ('dify_search', 'en', 'Dify Knowledge Search', 'Search a Dify knowledge base and return the most relevant results for your query.'),
    ('download_from_s3', 'zh', '从 S3 下载', '将已授权的 S3/MinIO 对象下载到本轮隔离工作区，返回供文件工具使用的本地路径。'),
    ('download_from_s3', 'en', 'Download from S3', 'Download an authorized S3/MinIO object into the run workspace and return a local path for file tools.'),
    ('exa_search', 'zh', 'Exa 网页搜索', '使用 Exa 进行互联网搜索，返回与你的查询最相关的结果。'),
    ('exa_search', 'en', 'Exa Web Search', 'Search the internet with Exa and return the most relevant results for your query.'),
    ('get_email', 'zh', '获取邮件', '获取邮件，支持按时间范围和发件人筛选。'),
    ('get_email', 'en', 'Get Email', 'Get emails from the mail server, filtered by time range and sender.'),
    ('haotian_search', 'zh', 'Haotian 知识库检索', '在 Haotian 外部知识库中检索，返回与你的查询最相关的结果。'),
    ('haotian_search', 'en', 'Haotian Knowledge Search', 'Search Haotian external knowledge bases and return the most relevant results for your query.'),
    ('idata_search', 'zh', 'iData 知识库检索', '在 iData 知识库中搜索，返回与你的查询最相关的结果。'),
    ('idata_search', 'en', 'iData Knowledge Search', 'Search the iData knowledge base and return the most relevant results for your query.'),
    ('ind_aidp_search', 'zh', '独立 AIDP 检索', '检索独立配置的 AIDP 知识库，每次调用可传入不同的 kds_list。'),
    ('ind_aidp_search', 'en', 'Independent AIDP Search', 'Search independently configured AIDP knowledge bases; each call can pass a different kds_list.'),
    ('knowledge_base_search', 'zh', '知识库检索', '执行本地知识库检索并返回最相关的结果。'),
    ('knowledge_base_search', 'en', 'Knowledge Base Search', 'Search the local knowledge base and return the most relevant results.'),
    ('linkup_search', 'zh', 'Linkup 网页搜索', '使用 Linkup API 进行搜索，返回与你的查询最相关的结果。'),
    ('linkup_search', 'en', 'Linkup Web Search', 'Search with the Linkup API and return the most relevant results for your query.'),
    ('list_directory', 'zh', '列出目录', '以树形结构列出工作区目录内容及文件元数据。'),
    ('list_directory', 'en', 'List Directory', 'List workspace directory contents as a tree with file metadata.'),
    ('move_item', 'zh', '移动文件/目录', '移动工作区文件或目录；目标父目录不存在时自动创建，目标已存在时不会覆盖。'),
    ('move_item', 'en', 'Move Item', 'Move a workspace file or directory; missing destination parents are created and existing targets are not overwritten.'),
    ('mssql_database', 'zh', 'SQL Server 数据库', '在 Microsoft SQL Server 数据库上执行 SQL 查询，支持参数绑定和安全控制。'),
    ('mssql_database', 'en', 'SQL Server Database', 'Execute SQL queries on a Microsoft SQL Server database with parameter binding and safety controls.'),
    ('mysql_database', 'zh', 'MySQL 数据库', '在 MySQL 数据库上执行 SQL 查询，支持参数绑定和安全控制。'),
    ('mysql_database', 'en', 'MySQL Database', 'Execute SQL queries on a MySQL database with parameter binding and safety controls.'),
    ('parallel_executor', 'zh', '并行执行', '并行执行多个互不依赖的工具或子智能体调用；有依赖的调用须串行执行。'),
    ('parallel_executor', 'en', 'Parallel Executor', 'Run independent tools or sub-agents in parallel; dependent calls must run sequentially.'),
    ('postgres_database', 'zh', 'PostgreSQL 数据库', '在 PostgreSQL 数据库上执行 SQL 查询，支持参数绑定和安全控制。'),
    ('postgres_database', 'en', 'PostgreSQL Database', 'Execute SQL queries on a PostgreSQL database with parameter binding and safety controls.'),
    ('ragflow_search', 'zh', 'RAGFlow 知识库检索', '在 RAGFlow 知识库中搜索，返回与你的查询最相关的结果。'),
    ('ragflow_search', 'en', 'RAGFlow Knowledge Search', 'Search a RAGFlow knowledge base and return the most relevant results for your query.'),
    ('read_file', 'zh', '读取文件', '读取工作区文件，返回内容和文件元数据。'),
    ('read_file', 'en', 'Read File', 'Read a workspace file and return its content with file metadata.'),
    ('search_memory', 'zh', '搜索记忆', '在记忆中搜索来自之前交互的相关信息。'),
    ('search_memory', 'en', 'Search Memory', 'Search memory for relevant information from previous interactions.'),
    ('send_email', 'zh', '发送邮件', '向指定收件人发送 HTML 格式邮件，支持抄送和密送。'),
    ('send_email', 'en', 'Send Email', 'Send HTML email to specified recipients, with CC and BCC support.'),
    ('store_memory', 'zh', '保存记忆', '将重要信息保存为短期记忆素材，以便未来回忆。'),
    ('store_memory', 'en', 'Store Memory', 'Save important information as short-term memory for future recall.'),
    ('tavily_search', 'zh', 'Tavily 网页搜索', '使用 Tavily 进行互联网搜索，返回与你的查询最相关的结果。'),
    ('tavily_search', 'en', 'Tavily Web Search', 'Search the internet with Tavily and return the most relevant results for your query.'),
    ('terminal', 'zh', '终端', '通过 SSH 在远程终端上执行 shell 命令，支持会话管理。'),
    ('terminal', 'en', 'Terminal', 'Execute shell commands on a remote terminal over SSH with session support.'),
    ('upload_to_s3', 'zh', '上传到 S3', '将本轮工作区文件上传到 S3/MinIO，返回永久 S3 对象地址。'),
    ('upload_to_s3', 'en', 'Upload to S3', 'Upload a workspace file to S3/MinIO and return a permanent S3 URL.')
) AS v(tool_name, locale, display_name, display_description)
WHERE NOT EXISTS (
    SELECT 1
    FROM nexent.ag_tool_display_text_t AS t
    WHERE t.tool_name = v.tool_name
      AND t.locale = v.locale
      AND t.delete_flag = 'N'
);
