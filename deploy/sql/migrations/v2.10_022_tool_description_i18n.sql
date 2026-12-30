-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Tool descriptions are model-facing prompt text. Keep the original
-- description column untouched, add locale-specific columns, seed built-in
-- local tools from the SDK catalog, and remove the retired display-text table.
ALTER TABLE nexent.ag_tool_info_t
    ADD COLUMN IF NOT EXISTS description_zh VARCHAR,
    ADD COLUMN IF NOT EXISTS description_en VARCHAR;

COMMENT ON COLUMN nexent.ag_tool_info_t.description_zh IS 'Chinese tool description used in model prompts';
COMMENT ON COLUMN nexent.ag_tool_info_t.description_en IS 'English tool description used in model prompts';

WITH seed(name, class_name, description_en, description_zh, output_type, category, labels, is_user_selectable) AS (
    VALUES
    ('aidp_search', 'AidpSearchTool', 'Searches AIDP knowledge bases using configured vector, full-text, graph or combined retrieval. Returns text, table, and image chunks with title and text content. Image chunks include a safe Markdown image marker. When an image is relevant, copy that marker unchanged into the answer near the paragraph it illustrates; never invent or expose an image URL. Use when users ask about domain-specific knowledge stored in AIDP knowledge bases.', '按已配置的向量、全文、图谱或组合方式检索 AIDP 知识库，返回可引用的文本、表格和图片结果。', 'string', 'search', NULL, FALSE),
    ('analyze_audio', 'AnalyzeAudioTool', 'This tool uses the configured video understanding model to understand audio based on your query and then returns an audio analysis result.
It is used to understand and analyze one audio file, with sources supporting S3 URLs (s3://bucket/key or /bucket/key), HTTP, and HTTPS URLs.
Use this tool when you want to retrieve information contained in audio and provide the audio URL and your query.', '使用视频理解模型，根据你的问题理解音频，并返回音频分析结果。可用于理解和分析一个音频文件，支持 S3 URL（s3://bucket/key 或 /bucket/key）、HTTP 和 HTTPS URL。', 'string', 'multimodal', NULL, TRUE),
    ('analyze_image', 'AnalyzeImageTool', 'This tool uses the configured image understanding model to understand images based on your query and then returns a description of the image.
It is used to understand and analyze multiple images, with image sources supporting S3 URLs (s3://bucket/key or /bucket/key), HTTP, and HTTPS URLs.
Use this tool when you want to retrieve information contained in an image and provide the image''s URL and your query.', '使用图片理解模型，根据你的提示词来理解图像，并返回图像的描述。可用于理解和分析多张图片，支持 S3 URLs（s3://bucket/key 或 /bucket/key）、HTTP 和 HTTPS URL。', 'array', 'multimodal', NULL, TRUE),
    ('analyze_text_file', 'AnalyzeTextFileTool', 'Extract content from text files and analyze them using a large language model based on your query. Supports multiple files from S3 URLs (s3://bucket/key or /bucket/key), HTTP, and HTTPS URLs. The tool will extract text content from each file and return an analysis based on your question.', '从文本文件中提取内容，并根据你的问题使用大语言模型进行分析。支持来自 S3、HTTP 和 HTTPS URL 的多个文件。支持 s3://bucket/key、/bucket/key、http:// 和 https:// URL。该工具将从每个文件中提取文本内容，并根据你的问题返回分析结果。', 'array', 'multimodal', NULL, TRUE),
    ('analyze_video', 'AnalyzeVideoTool', 'This tool uses the configured video understanding model to understand video based on your query and then returns a video analysis result.
It is used to understand and analyze one video, with sources supporting S3 URLs (s3://bucket/key or /bucket/key), HTTP, and HTTPS URLs.
Use this tool when you want to retrieve information contained in a video and provide the video URL and your query.', '使用视频理解模型，根据你的问题理解视频，并返回视频分析结果。可用于理解和分析一个视频，支持 S3 URL（s3://bucket/key 或 /bucket/key）、HTTP 和 HTTPS URL。', 'string', 'multimodal', NULL, TRUE),
    ('create_directory', 'CreateDirectoryTool', 'Create a workspace directory; an existing directory is left unchanged.', '在工作区创建目录；目标目录已存在时保持原状。', 'string', 'file', NULL, TRUE),
    ('create_file', 'CreateFileTool', 'Create a workspace file and write content to it. Missing parent directories are created.', '在工作区创建文件并写入内容；父目录不存在时自动创建。', 'string', 'file', NULL, TRUE),
    ('datamate_search', 'DataMateSearchTool', 'Performs a DataMate knowledge base search based on your query then returns the top search results. A tool for retrieving domain-specific knowledge, documents, and information stored in the DataMate knowledge base. Use this tool when users ask questions related to specialized knowledge, technical documentation, domain expertise, or any information that has been indexed in the DataMate knowledge base. Suitable for queries requiring access to stored knowledge that may not be publicly available.', '基于你的查询词在 DataMate 知识库中进行搜索，返回最相关的搜索结果。适用于检索 DataMate 知识库中存储的领域专业知识、文档和信息。当用户询问与专业知识、技术文档、领域专长或任何已在 DataMate 知识库中建立索引的信息相关的问题时，请使用此工具。', 'string', 'search', NULL, TRUE),
    ('deepseek_search', 'DeepSeekSearchTool', 'Search public webpages using DeepSeek for current information and return citable sources.', '使用 DeepSeek 检索公开网页，获取实时信息并返回可引用的来源。', 'string', 'search', '["search"]'::jsonb, TRUE),
    ('delete_directory', 'DeleteDirectoryTool', 'Permanently delete a workspace directory and all its contents.', '永久删除工作区目录及其全部内容，此操作不可恢复。', 'string', 'file', NULL, TRUE),
    ('delete_file', 'DeleteFileTool', 'Delete one workspace file. This action is irreversible and does not delete directories.', '删除单个工作区文件。此操作不可恢复，也不会删除目录。', 'string', 'file', NULL, TRUE),
    ('dify_search', 'DifySearchTool', 'Performs a search on a Dify knowledge base based on your query then returns the top search results. A tool for retrieving domain-specific knowledge, documents, and information stored in Dify knowledge bases. Use this tool when users ask questions related to specialized knowledge, technical documentation, domain expertise, or any information that has been indexed in Dify knowledge bases. Suitable for queries requiring access to stored knowledge that may not be publicly available.', '基于你的查询词在 Dify 知识库中进行搜索，返回最相关的搜索结果。适用于检索 Dify 知识库中存储的领域专业知识、文档和信息。当用户询问与专业知识、技术文档、领域专长或任何已在 Dify 知识库中建立索引的信息相关的问题时，请使用此工具。', 'string', 'search', NULL, TRUE),
    ('download_from_s3', 'DownloadFromS3Tool', 'Download an authorized S3/MinIO object into the run workspace. Returns a local path for subsequent file tools.', '将已授权的 S3/MinIO 对象下载到本轮隔离工作区，返回供文件工具使用的本地路径。', 'string', 'file', NULL, FALSE),
    ('exa_search', 'ExaSearchTool', 'Performs a internet search based on your query (think a Google search) then returns the top search results. A tool for retrieving publicly available information, news, general knowledge, or non-proprietary data from the internet. Use this for real-time open-domain updates, broad topics, or or general knowledge queries', '基于你的查询词进行互联网搜索，返回最相关的搜索结果。适用于获取公开信息、新闻、通用知识或互联网上的非专有数据。特别适合实时信息更新、广泛话题或通用知识查询。', 'string', 'search', NULL, TRUE),
    ('get_email', 'GetEmailTool', 'Get emails from email server. Supports filtering emails by time range and sender (sender must be an email address, not a name or non-ASCII string; subject filtering is not supported due to IMAP limitations).', '获取邮件，支持按时间范围和发件人筛选。受 IMAP 限制，暂不支持按主题筛选。', 'string', 'email', NULL, TRUE),
    ('haotian_search', 'HaotianSearchTool', 'Performs a search on Haotian external knowledge bases based on your query then returns the top search results.', '基于你的查询词在 Haotian 外部知识库中进行检索，返回最相关的搜索结果。', 'string', 'search', NULL, TRUE),
    ('idata_search', 'IdataSearchTool', 'Performs a search on an iData knowledge base based on your query then returns the top search results. A tool for retrieving domain-specific knowledge, documents, and information stored in iData knowledge bases. Use this tool when users ask questions related to specialized knowledge, technical documentation, domain expertise, or any information that has been indexed in iData knowledge bases. Suitable for queries requiring access to stored knowledge that may not be publicly available.', '基于你的查询词在 iData 知识库中进行搜索，返回最相关的搜索结果。适用于检索 iData 知识库中存储的领域专业知识、文档和信息。当用户询问与专业知识、技术文档、领域专长或任何已在 iData 知识库中建立索引的信息相关的问题时，请使用此工具。特别适合需要访问可能无法公开获取的存储知识的查询。', 'string', 'search', NULL, TRUE),
    ('ind_aidp_search', 'IndependentAidpSearchTool', 'Searches independently configured AIDP knowledge bases using configured vector, full-text, graph or combined retrieval. The configured knowledge bases are the default scope; callers may provide a different kds_list for one invocation. Image results include safe image markers; copy a relevant marker unchanged into the final answer and never invent or expose an AIDP image URL.', '按已配置的向量、全文、图谱或组合方式检索独立 AIDP 知识库。工具配置提供默认知识库范围，每次调用也可以传入不同的 kds_list。相关图片需原样引用结果中的安全图片标记。', 'string', 'search', NULL, TRUE),
    ('linkup_search', 'LinkupSearchTool', 'Performs a search using the Linkup API and returns the top search results. A tool for retrieving publicly available information, news, general knowledge, or non-proprietary data from the internet. Use this for real-time open-domain updates, broad topics, or general knowledge queries.', '使用 Linkup API 进行搜索，返回最相关的搜索结果。适用于获取公开信息、新闻、通用知识或互联网上的非专有数据。特别适合实时信息更新、广泛话题或通用知识查询。', 'string', 'search', NULL, TRUE),
    ('list_directory', 'ListDirectoryTool', 'List workspace directory contents as a tree with file metadata.', '以树形结构列出工作区目录内容及文件元数据。', 'string', 'file', NULL, TRUE),
    ('move_item', 'MoveItemTool', 'Move a workspace file or directory. Missing destination parents are created; existing targets are never overwritten.', '移动工作区文件或目录；目标父目录不存在时自动创建，目标已存在时不会覆盖。', 'string', 'file', NULL, TRUE),
    ('mssql_database', 'MsSqlTool', 'Execute SQL queries on Microsoft SQL Server database. This tool provides a standardized interface for AI agents to query SQL Server databases. It supports parameter binding and security controls. Security restrictions: DROP DATABASE, GRANT, REVOKE, CREATE USER, INTO OUTFILE, LOAD DATA INFILE, and EXEC xp_* are forbidden. UPDATE and DELETE statements require a WHERE clause. Input: sql, parameters (optional). Output: JSON containing execution status, column names, rows, row_count, and execution_time_ms.', '在 Microsoft SQL Server 数据库上执行 SQL 查询。该工具为 AI 智能体提供标准化的 SQL Server 数据库操作接口。支持参数绑定和安全控制。安全限制：禁止执行 DROP DATABASE、GRANT、REVOKE、CREATE USER、INTO OUTFILE、LOAD DATA INFILE、EXEC xp_* 等危险操作。UPDATE 和 DELETE 语句必须包含 WHERE 子句。输入：sql、parameters（可选）。输出：JSON格式的执行状态、列名、行数据、行数、执行时间。', 'string', 'database', NULL, TRUE),
    ('mysql_database', 'MySqlTool', 'Execute SQL queries on MySQL database. This tool provides a standardized interface for AI agents to query MySQL databases. It supports parameter binding and security controls. Security restrictions: DROP DATABASE, GRANT, REVOKE, CREATE USER, INTO OUTFILE, LOAD DATA INFILE are forbidden. UPDATE and DELETE statements require a WHERE clause. Input: sql, parameters (optional). Output: JSON containing execution status, column names, rows, row_count, and execution_time_ms.', '在 MySQL 数据库上执行 SQL 查询。该工具为 AI 智能体提供标准化的 MySQL 数据库操作接口。支持参数绑定和安全控制。安全限制：禁止执行 DROP DATABASE、GRANT、REVOKE、CREATE USER、INTO OUTFILE、LOAD DATA INFILE 等危险操作。UPDATE 和 DELETE 语句必须包含 WHERE 子句。输入：sql、parameters（可选）。输出：JSON格式的执行状态、列名、行数据、行数、执行时间。', 'string', 'database', NULL, TRUE),
    ('parallel_executor', 'ParallelExecutorTool', 'Run independent available tools or sub-agents in parallel. Dependent calls must run sequentially.', '并行执行多个互不依赖的可用工具或子智能体调用。有依赖的调用须串行执行。', 'any', NULL, NULL, TRUE),
    ('postgres_database', 'PostgreSqlTool', 'Execute SQL queries on PostgreSQL database. This tool provides a standardized interface for AI agents to query PostgreSQL databases. It supports parameter binding and security controls. Security restrictions: DROP DATABASE, GRANT, REVOKE, CREATE USER, INTO OUTFILE, LOAD DATA INFILE are forbidden. UPDATE and DELETE statements require a WHERE clause. Input: sql, parameters (optional). Output: JSON containing execution status, column names, rows, row_count, and execution_time_ms.', '在 PostgreSQL 数据库上执行 SQL 查询。该工具为 AI 智能体提供标准化的 PostgreSQL 数据库操作接口。支持参数绑定和安全控制。安全限制：禁止执行 DROP DATABASE、GRANT、REVOKE、CREATE USER、INTO OUTFILE、LOAD DATA INFILE 等危险操作。UPDATE 和 DELETE 语句必须包含 WHERE 子句。输入：sql、parameters（可选）。输出：JSON格式的执行状态、列名、行数据、行数、执行时间。', 'string', 'database', NULL, TRUE),
    ('ragflow_search', 'RAGFlowSearchTool', 'Performs a search on a RAGFlow knowledge base based on your query then returns the top search results. A tool for retrieving domain-specific knowledge, documents, and information stored in RAGFlow knowledge bases. Use this tool when users ask questions related to specialized knowledge, technical documentation, domain expertise, or any information that has been indexed in RAGFlow datasets. Suitable for queries requiring access to stored knowledge that may not be publicly available.', '基于你的查询词在 RAGFlow 知识库中进行搜索，返回最相关的搜索结果。适用于检索 RAGFlow 知识库中存储的领域专业知识、文档和信息。当用户询问与专业知识、技术文档、领域专长或任何已在 RAGFlow 知识库中建立索引的信息相关的问题时，请使用此工具。', 'string', 'search', NULL, TRUE),
    ('read_file', 'ReadFileTool', 'Read a workspace file and return its content with file metadata.', '读取工作区文件，返回内容和文件元数据。', 'string', 'file', NULL, TRUE),
    ('search_memory', 'SearchMemoryTool', 'Search memory for relevant information from previous interactions. Use this when you need context about the user''s preferences, past decisions, or previously discussed topics that aren''t in the current conversation. The system already provides some memory context automatically -- use this tool when you need to search for specific information not already available.', '在记忆中搜索来自之前交互的相关信息。当你需要了解用户的偏好、过去的决策或当前对话中未提及的之前讨论过的话题时使用此工具。系统已自动提供一些记忆上下文 -- 仅在需要搜索尚未提供的特定信息时使用此工具。', 'string', 'search', NULL, TRUE),
    ('send_email', 'SendEmailTool', 'Send email to specified recipients. Supports only HTML formatted email content, and can add multiple recipients, CC, and BCC.', '发送邮件：向指定收件人发送 HTML 格式邮件，支持添加多个收件人、抄送和密送。', 'string', 'email', NULL, TRUE),
    ('store_memory', 'StoreMemoryTool', 'Save important information as short-term memory evidence for future recall and autonomous Dreaming consolidation. Use this when the user shares personal preferences, facts about themselves, project context, or instructions that should persist across the current conversation. Do NOT store transient information like temporary calculations, information already in the knowledge base, or data the user explicitly says to forget.', '将重要信息保存为短期记忆素材，以便未来回忆并由 Dreaming 自主整合。当用户分享个人偏好、关于自己的事实、项目上下文或应在本对话中保留的指令时使用此工具。不要存储临时信息，如临时计算结果、知识库中已有的信息或用户明确要求遗忘的数据。', 'string', 'database', NULL, TRUE),
    ('tavily_search', 'TavilySearchTool', 'Performs a internet search based on your query (think a Google search) then returns the top search results. A tool for retrieving publicly available information, news, general knowledge, or non-proprietary data from the internet. Use this for real-time open-domain updates, broad topics, or or general knowledge queries', '基于你的查询词进行互联网搜索，返回最相关的搜索结果。适用于获取公开信息、新闻、通用知识或互联网上的非专有数据。特别适合实时信息更新、广泛话题或通用知识查询。', 'string', 'search', NULL, TRUE),
    ('terminal', 'TerminalTool', 'Execute shell commands on a remote terminal via SSH connection. Supports session management to maintain shell state across commands. Uses password authentication for secure connection. Returns the command output as a string.', '通过 SSH 连接在远程终端上执行 shell 命令。支持会话管理以在多个命令之间保持 shell 状态。使用密码认证确保连接安全。返回命令执行的输出结果。', 'string', 'terminal', NULL, TRUE),
    ('upload_to_s3', 'UploadToS3Tool', 'Upload a file from this run''s workspace to S3/MinIO. Returns a permanent S3 URL. Use that URL in user-facing Markdown links and images; never create or expose a presigned URL in the final answer.', '将本轮工作区文件上传到 S3/MinIO，返回永久 S3 对象地址；最终回答中的文件链接和图片必须使用该 S3 地址，不要创建或暴露预签名链接。', 'string', 'file', NULL, FALSE),
    ('knowledge_base_search', 'KnowledgeBaseSearchTool', 'Performs a local knowledge base search based on your query then returns the top search results. A tool for retrieving domain-specific knowledge, documents, and information stored in the local knowledge base. Use this tool when users ask questions related to specialized knowledge, technical documentation, domain expertise, personal notes, or any information that has been indexed in the knowledge base. Suitable for queries requiring access to stored knowledge that may not be publicly available.', '执行本地知识库检索并返回最相关的结果。', 'string', 'search', NULL, FALSE)
),
updated AS (
    UPDATE nexent.ag_tool_info_t AS t
    SET description_en = CASE
            WHEN NULLIF(btrim(t.description_en), '') IS NULL THEN s.description_en
            ELSE t.description_en
        END,
        description_zh = CASE
            WHEN NULLIF(btrim(t.description_zh), '') IS NULL THEN s.description_zh
            ELSE t.description_zh
        END
    FROM seed AS s
    WHERE t.source = 'local'
      AND t.delete_flag = 'N'
      AND t.name = s.name
      AND (
          (NULLIF(btrim(t.description_en), '') IS NULL AND s.description_en IS NOT NULL)
          OR (NULLIF(btrim(t.description_zh), '') IS NULL AND s.description_zh IS NOT NULL)
      )
    RETURNING 1
)
INSERT INTO nexent.ag_tool_info_t (
    name, class_name, description_zh, description_en, source, author, usage,
    params, inputs, output_type, category, labels, is_user_selectable,
    is_available, origin_name, created_by, updated_by, delete_flag
)
SELECT
    s.name, s.class_name, s.description_zh, s.description_en, 'local',
    'asset_owner_tenant_id', NULL, '[]'::json, '{}', s.output_type,
    s.category, COALESCE(s.labels, '[]'::jsonb), s.is_user_selectable,
    TRUE, s.name, 'system', 'system', 'N'
FROM seed AS s
WHERE NOT EXISTS (
    SELECT 1
    FROM nexent.ag_tool_info_t AS t
    WHERE t.author = 'asset_owner_tenant_id'
      AND t.source = 'local'
      AND t.delete_flag = 'N'
      AND t.name = s.name
);

DROP TABLE IF EXISTS nexent.ag_tool_display_text_t;
