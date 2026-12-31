// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
// https://vitepress.dev/reference/site-config
import { defineConfig } from "vitepress";

export default defineConfig({
  // Set base path for GitHub Pages deployment
  base: (globalThis as any).process?.env?.GITHUB_PAGES ? "/nexent/" : "/",
  title: "Nexent Doc",
  description:
    "A zero-code platform for auto-generating production-grade AI agents using Harness Engineering principles.",

  // Add favicon to head
  head: [
    [
      "link",
      {
        rel: "icon",
        href: (globalThis as any).process?.env?.GITHUB_PAGES
          ? "/nexent/favicon.ico"
          : "/doc/favicon.ico",
      },
    ],
  ],

  // Ignore localhost links as they are meant for local deployment access
  ignoreDeadLinks: [
    // Ignore localhost links for main app
    /^http:\/\/localhost:3000/,
    // Ignore localhost links for monitoring services
    /^http:\/\/localhost:3005/, // Grafana
    /^http:\/\/localhost:9090/, // Prometheus
    /^http:\/\/localhost:16686/, // Jaeger
    /^http:\/\/localhost:8000/, // Metrics endpoint
    /^http:\/\/localhost:5601/, // Kibana
  ],

  locales: {
    en: {
      label: "English",
      lang: "en",
      themeConfig: {
        nav: [
          { text: "Home", link: "http://nexent.tech" },
          { text: "Docs", link: "/en/getting-started/overview" },
        ],
        sidebar: [
          {
            text: "Overview",
            collapsed: false,
            items: [
              { text: "Overview", link: "/en/getting-started/overview" },
              { text: "Key Features", link: "/en/getting-started/features" },
              {
                text: "Software Architecture",
                link: "/en/getting-started/software-architecture",
              },
            ],
          },
          {
            text: "Deployment & Upgrade",
            collapsed: false,
            items: [
              {
                text: "Installation & Deployment",
                collapsed: false,
                items: [
                  {
                    text: "Connect to AIDP before installation",
                    link: "/en/quick-start/aidp-setup",
                  },
                  {
                    text: "Docker",
                    link: "/en/quick-start/installation",
                  },
                  {
                    text: "Kubernetes",
                    link: "/en/quick-start/kubernetes-installation",
                  },
                ],
              },
              {
                text: "Upgrade Guide",
                collapsed: false,
                items: [
                  {
                    text: "Docker",
                    link: "/en/quick-start/upgrade-guide",
                  },
                  {
                    text: "Kubernetes",
                    link: "/en/quick-start/kubernetes-upgrade-guide",
                  },
                ],
              },
              {
                text: "Rollback Guide",
                collapsed: false,
                items: [
                  { text: "Docker", link: "/en/quick-start/rollback-guide" },
                  {
                    text: "Kubernetes",
                    link: "/en/quick-start/kubernetes-rollback-guide",
                  },
                ],
              },
              { text: "FAQ", link: "/en/quick-start/faq" },
            ],
          },
          {
            "text": "User Guide",
            "collapsed": false,
            "items": [
              {
                "text": "Home Page",
                "link": "/en/user-guide/home-page"
              },
              {
                "text": "Invitation Code Guide",
                "link": "/en/user-guide/invitation-code"
              },
              {
                "text": "Workbench",
                "link": "/en/user-guide/workbench"
              },
              {
                "text": "Agent Chat",
                "link": "/en/user-guide/start-chat"
              },
              {
                "text": "Automation Tasks",
                "link": "/en/user-guide/auto-tasks"
              },
              {
                "text": "Model Configuration",
                "link": "/en/user-guide/model-configuration"
              },
              {
                "text": "Knowledge Base Configuration",
                "link": "/en/user-guide/knowledge-configuration"
              },
              {
                "text": "AIDP knowledge bases",
                "link": "/en/user-guide/aidp-knowledge",
                "collapsed": false,
                "items": [
                  {
                    "text": "Create and manage knowledge bases",
                    "link": "/en/user-guide/aidp-knowledge/create"
                  },
                  {
                    "text": "Import files and track progress",
                    "link": "/en/user-guide/aidp-knowledge/import"
                  },
                  {
                    "text": "Manage files and document chunks",
                    "link": "/en/user-guide/aidp-knowledge/files"
                  },
                  {
                    "text": "Manage term aliases",
                    "link": "/en/user-guide/aidp-knowledge/aliases"
                  }
                ]
              },
              {
                "text": "Ontologies",
                "link": "/en/user-guide/ontology",
                "collapsed": false,
                "items": [
                  {
                    "text": "Create and manage ontologies",
                    "link": "/en/user-guide/ontology/manage"
                  },
                  {
                    "text": "Manage entities and relationships",
                    "link": "/en/user-guide/ontology/entities"
                  },
                  {
                    "text": "Define metadata and ontology rules",
                    "link": "/en/user-guide/ontology/rules"
                  },
                  {
                    "text": "Link and verify a knowledge base",
                    "link": "/en/user-guide/ontology/link"
                  }
                ]
              },
              {
                "text": "Agent Configuration",
                "link": "/en/user-guide/agent-configuration",
                "collapsed": false,
                "items": [
                  {
                    "text": "Configure AIDP knowledge base retrieval",
                    "link": "/en/user-guide/agent-configuration/aidp-retrieval"
                  },
                  {
                    "text": "A2A Configuration",
                    "link": "/en/user-guide/a2a-configuration"
                  }
                ]
              },
              {
                "text": "Memory Configuration",
                "link": "/en/user-guide/memory-configuration"
              },
              {
                "text": "Agent Evaluation",
                "link": "/en/user-guide/evaluation",
                "collapsed": false,
                "items": [
                  {
                    "text": "Create an Evaluation Task",
                    "link": "/en/user-guide/evaluation/create-task"
                  },
                  {
                    "text": "Manage Evaluation Sets",
                    "link": "/en/user-guide/evaluation/sets"
                  },
                  {
                    "text": "Configure Evaluators",
                    "link": "/en/user-guide/evaluation/evaluators"
                  },
                  {
                    "text": "View Results and Annotations",
                    "link": "/en/user-guide/evaluation/results"
                  }
                ]
              },
              {
                "text": "Resource Repository",
                "collapsed": false,
                "items": [
                  {
                    "text": "Find and share resources",
                    "link": "/en/user-guide/resource-repository/overview"
                  },
                  {
                    "text": "Agent Repository",
                    "link": "/en/user-guide/resource-repository/agent-repository"
                  },
                  {
                    "text": "MCP Repository",
                    "link": "/en/user-guide/resource-repository/mcp-repository"
                  },
                  {
                    "text": "Skill Repository",
                    "link": "/en/user-guide/resource-repository/skill-repository",
                    "collapsed": false,
                    "items": [
                      {
                        "text": "Official Skills",
                        "link": "/en/user-guide/resource-repository/official-skills"
                      }
                    ]
                  }
                ]
              },
              {
                "text": "Built-in Tools",
                "link": "/en/user-guide/local-tools/",
                "collapsed": false,
                "items": [
                  {
                    "text": "File Tools",
                    "link": "/en/user-guide/local-tools/file-tools"
                  },
                  {
                    "text": "Email Tools",
                    "link": "/en/user-guide/local-tools/email-tools"
                  },
                  {
                    "text": "Search Tools",
                    "link": "/en/user-guide/local-tools/search-tools"
                  },
                  {
                    "text": "Multimodal Tools",
                    "link": "/en/user-guide/local-tools/multimodal-tools"
                  },
                  {
                    "text": "Terminal Tool",
                    "link": "/en/user-guide/local-tools/terminal-tool"
                  },
                  {
                    "text": "SQL Tools",
                    "link": "/en/user-guide/local-tools/sql-tools"
                  }
                ]
              },
              {
                "text": "Observability Center",
                "link": "/en/user-guide/observability"
              },
              {
                "text": "Resource Management",
                "link": "/en/user-guide/resource-management",
                "collapsed": false,
                "items": [
                  {
                    "text": "User Management",
                    "link": "/en/user-guide/users-and-permissions#user-management",
                    "collapsed": false,
                    "items": [
                      {
                        "text": "Import users from Excel",
                        "link": "/en/user-guide/user-import"
                      },
                      {
                        "text": "Reset passwords",
                        "link": "/en/user-guide/users-and-permissions#reset-password"
                      },
                      {
                        "text": "Delete users",
                        "link": "/en/user-guide/users-and-permissions#delete-users"
                      },
                      {
                        "text": "Sign-in and profile",
                        "link": "/en/user-guide/users-and-permissions#login-and-registration-fields"
                      }
                    ]
                  },
                  {
                    "text": "User Group Management",
                    "link": "/en/user-guide/users-and-permissions#user-group-management"
                  },
                  {
                    "text": "Custom Roles",
                    "link": "/en/user-guide/users-and-permissions#custom-roles"
                  },
                  {
                    "text": "Permission Catalog",
                    "link": "/en/user-guide/users-and-permissions#permission-catalog-and-permission-points"
                  },
                  {
                    "text": "Resource Grants",
                    "link": "/en/user-guide/users-and-permissions#resource-grants"
                  }
                ]
              },
              {
                "text": "Operations Management",
                "link": "/en/user-guide/monitor",
                "collapsed": false,
                "items": [
                  {
                    "text": "Operations Dashboard",
                    "link": "/en/user-guide/operations/dashboard"
                  },
                  {
                    "text": "System Configuration",
                    "link": "/en/user-guide/operations/configuration"
                  }
                ]
              },
              {
                "text": "External Platform Integration",
                "collapsed": false,
                "items": [
                  {
                    "text": "ModelEngine Integration",
                    "link": "/en/user-guide/modelengine"
                  },
                  {
                    "text": "Dify Integration",
                    "link": "/en/user-guide/dify"
                  },
                  {
                    "text": "RAGFlow Integration",
                    "link": "/en/user-guide/ragflow"
                  },
                  {
                    "text": "Haotian Integration",
                    "link": "/en/user-guide/haotian"
                  },
                  {
                    "text": "iData Integration",
                    "link": "/en/user-guide/idata"
                  },
                  {
                    "text": "AIDP Integration",
                    "link": "/en/user-guide/aidp"
                  }
                ]
              }
            ]
          },
          {
            text: "Developer Guide",
            collapsed: false,
            items: [
              {
                text: "Developer Guide",
                collapsed: false,
                items: [
                  { text: "Overview", link: "/en/developer-guide/overview" },
                  { text: "Environment Setup", link: "/en/developer-guide/environment-setup" },
                ],
              },
              {
                text: "Frontend Development",
                collapsed: false,
                items: [
                  { text: "Overview", link: "/en/frontend/overview" },
                ],
              },
              {
                text: "Backend Development",
                collapsed: false,
                items: [
                  { text: "Overview", link: "/en/backend/overview" },
                  { text: "API Reference", link: "/en/backend/api-reference" },
                  {
                    text: "Tools Integration",
                    collapsed: false,
                    items: [
                      {
                        text: "Nexent Tools",
                        link: "/en/backend/tools/nexent-native",
                      },
                      {
                        text: "LangChain Tools",
                        link: "/en/backend/tools/langchain",
                      },
                      { text: "MCP Tools", link: "/en/backend/tools/mcp" },
                    ],
                  },
                  {
                    text: "Prompt Development",
                    link: "/en/backend/prompt-development",
                  },
                  {
                    text: "Version Management",
                    link: "/en/backend/version-management",
                  },
                  {
                    text: "Skills Overview",
                    link: "/en/backend/skills/overview",
                  },
                ],
              },
              {
                text: "Documentation Development",
                collapsed: false,
                items: [
                  { text: "Docs Development Guide", link: "/en/docs-development" },
                ],
              },
              {
                text: "Container Build & Containerized Development",
                collapsed: false,
                items: [
                  { text: "Docker Build", link: "/en/deployment/docker-build" },
                  { text: "Dev Container", link: "/en/deployment/devcontainer" },
                ],
              },
              {
                text: "Testing",
                collapsed: false,
                items: [
                  { text: "Overview", link: "/en/testing/overview" },
                  { text: "Backend Testing", link: "/en/testing/backend" },
                ],
              },
            ],
          },
          {
            text: "Third-Party Integration",
            collapsed: false,
            items: [
              {
                text: "Integration Overview",
                link: "/en/integration/",
              },
              {
                text: "Integration-In (Inbound)",
                link: "/en/integration/integration-in/overview",
                collapsed: false,
                items: [
                  {
                    text: "MCP Service Integration",
                    link: "/en/integration/integration-in/mcp",
                  },
                  {
                    text: "Skill Integration",
                    link: "/en/integration/integration-in/skills",
                  },
                  {
                    text: "Agent Integration",
                    link: "/en/integration/integration-in/agents",
                  },
                ],
              },
              {
                text: "Integration-Out (Outbound)",
                link: "/en/integration/integration-out/overview",
                collapsed: false,
                items: [
                  {
                    text: "Agent Export",
                    link: "/en/integration/integration-out/agents-export",
                  },
                  {
                    text: "Agent Publishing",
                    link: "/en/integration/integration-out/agents-publish",
                  },
                  {
                    text: "Northbound API",
                    link: "/en/integration/integration-out/northbound-api",
                  },
                ],
              },
              {
                text: "MCP Ecosystem",
                collapsed: false,
                items: [
                  { text: "Overview", link: "/en/mcp-ecosystem/overview" },
                  {
                    text: "MCP Recommendations",
                    link: "/en/mcp-ecosystem/mcp-recommendations",
                  },
                  {
                    text: "Use Cases",
                    link: "/en/mcp-ecosystem/use-cases",
                  },
                ],
              },
            ],
          },
          {
            text: "SDK Documentation",
            collapsed: false,
            items: [
              { text: "Overview", link: "/en/sdk/overview" },
              { text: "Basic Usage", link: "/en/sdk/basic-usage" },
              { text: "Features Explained", link: "/en/sdk/features" },
              {
                text: "Core Modules",
                collapsed: false,
                items: [
                  { text: "Agents", link: "/en/sdk/core/agents" },
                  { text: "Tools", link: "/en/sdk/core/tools" },
                  { text: "Models", link: "/en/sdk/core/models" },
                  { text: "Multimodal", link: "/en/sdk/core/multimodal" },
                ],
              },
              { text: "Performance Monitoring", link: "/en/sdk/monitoring" },
              { text: "OpenTelemetry Design", link: "/en/sdk/opentelemetry-design" },
              { text: "Vector Database", link: "/en/sdk/vector-database" },
              { text: "Data Processing", link: "/en/sdk/data-process" },
            ],
          },
          {
            text: "Community",
            collapsed: false,
            items: [
              { text: "Contributing", link: "/en/contributing" },
              {
                text: "Open Source Memorial Wall",
                link: "/en/opensource-memorial-wall",
              },
              { text: "Code of Conduct", link: "/en/code-of-conduct" },
              { text: "Security Policy", link: "/en/security" },
              { text: "Core Contributors", link: "/en/contributors" },
              { text: "License", link: "/en/license" },
            ],
          },
        ],
        socialLinks: [
          {
            icon: "github",
            link: "https://github.com/ModelEngine-Group/nexent",
          },
          { icon: "discord", link: "https://discord.gg/tb5H3S3wyv" },
          { icon: "wechat", link: "http://nexent.tech/contact" },
        ],
      },
    },
    zh: {
      label: "简体中文",
      lang: "zh-CN",
      themeConfig: {
        nav: [
          { text: "首页", link: "http://nexent.tech" },
          { text: "文档", link: "/zh/getting-started/overview" },
        ],
        sidebar: [
          {
            text: "概览",
            collapsed: false,
            items: [
              { text: "项目概览", link: "/zh/getting-started/overview" },
              { text: "核心特性", link: "/zh/getting-started/features" },
              {
                text: "软件架构",
                link: "/zh/getting-started/software-architecture",
              },
            ],
          },
          {
            text: "部署与升级",
            collapsed: false,
            items: [
              {
                text: "安装部署",
                collapsed: false,
                items: [
                  {
                    text: "安装前对接 AIDP",
                    link: "/zh/quick-start/aidp-setup",
                  },
                  {
                    text: "Docker",
                    link: "/zh/quick-start/installation",
                  },
                  {
                    text: "Kubernetes",
                    link: "/zh/quick-start/kubernetes-installation",
                  },
                ],
              },
              {
                text: "升级指南",
                collapsed: false,
                items: [
                  {
                    text: "Docker",
                    link: "/zh/quick-start/upgrade-guide",
                  },
                  {
                    text: "Kubernetes",
                    link: "/zh/quick-start/kubernetes-upgrade-guide",
                  },
                ],
              },
              {
                text: "回滚指南",
                collapsed: false,
                items: [
                  {
                    text: "Docker",
                    link: "/zh/quick-start/rollback-guide",
                  },
                  {
                    text: "Kubernetes",
                    link: "/zh/quick-start/kubernetes-rollback-guide",
                  },
                ],
              },
              { text: "常见问题", link: "/zh/quick-start/faq" },
            ],
          },
          {
            "text": "用户指南",
            "collapsed": false,
            "items": [
              {
                "text": "首页",
                "link": "/zh/user-guide/home-page"
              },
              {
                "text": "邀请码使用指南",
                "link": "/zh/user-guide/invitation-code"
              },
              {
                "text": "工作台",
                "link": "/zh/user-guide/workbench"
              },
              {
                "text": "智能体对话",
                "link": "/zh/user-guide/start-chat"
              },
              {
                "text": "自动任务",
                "link": "/zh/user-guide/auto-tasks"
              },
              {
                "text": "模型配置",
                "link": "/zh/user-guide/model-configuration"
              },
              {
                "text": "知识库配置",
                "link": "/zh/user-guide/knowledge-configuration"
              },
              {
                "text": "AIDP 知识库",
                "link": "/zh/user-guide/aidp-knowledge",
                "collapsed": false,
                "items": [
                  {
                    "text": "创建和管理知识库",
                    "link": "/zh/user-guide/aidp-knowledge/create"
                  },
                  {
                    "text": "导入文件并查看处理进度",
                    "link": "/zh/user-guide/aidp-knowledge/import"
                  },
                  {
                    "text": "管理文件和文档切片",
                    "link": "/zh/user-guide/aidp-knowledge/files"
                  },
                  {
                    "text": "管理术语别名",
                    "link": "/zh/user-guide/aidp-knowledge/aliases"
                  }
                ]
              },
              {
                "text": "本体库",
                "link": "/zh/user-guide/ontology",
                "collapsed": false,
                "items": [
                  {
                    "text": "创建和管理本体库",
                    "link": "/zh/user-guide/ontology/manage"
                  },
                  {
                    "text": "管理实体及其关系",
                    "link": "/zh/user-guide/ontology/entities"
                  },
                  {
                    "text": "设置元数据和本体规则",
                    "link": "/zh/user-guide/ontology/rules"
                  },
                  {
                    "text": "关联知识库并验证效果",
                    "link": "/zh/user-guide/ontology/link"
                  }
                ]
              },
              {
                "text": "智能体配置",
                "link": "/zh/user-guide/agent-configuration",
                "collapsed": false,
                "items": [
                  {
                    "text": "配置 AIDP 知识库检索",
                    "link": "/zh/user-guide/agent-configuration/aidp-retrieval"
                  },
                  {
                    "text": "A2A 配置",
                    "link": "/zh/user-guide/a2a-configuration"
                  }
                ]
              },
              {
                "text": "记忆配置",
                "link": "/zh/user-guide/memory-configuration"
              },
              {
                "text": "智能体评估",
                "link": "/zh/user-guide/evaluation",
                "collapsed": false,
                "items": [
                  {
                    "text": "创建评估任务",
                    "link": "/zh/user-guide/evaluation/create-task"
                  },
                  {
                    "text": "管理评测集",
                    "link": "/zh/user-guide/evaluation/sets"
                  },
                  {
                    "text": "配置评估器",
                    "link": "/zh/user-guide/evaluation/evaluators"
                  },
                  {
                    "text": "查看结果与标注",
                    "link": "/zh/user-guide/evaluation/results"
                  }
                ]
              },
              {
                "text": "资源仓库",
                "collapsed": false,
                "items": [
                  {
                    "text": "查找和共享资源",
                    "link": "/zh/user-guide/resource-repository/overview"
                  },
                  {
                    "text": "智能体仓库",
                    "link": "/zh/user-guide/resource-repository/agent-repository"
                  },
                  {
                    "text": "MCP 仓库",
                    "link": "/zh/user-guide/resource-repository/mcp-repository"
                  },
                  {
                    "text": "技能仓库",
                    "link": "/zh/user-guide/resource-repository/skill-repository",
                    "collapsed": false,
                    "items": [
                      {
                        "text": "官方 Skill",
                        "link": "/zh/user-guide/resource-repository/official-skills"
                      }
                    ]
                  }
                ]
              },
              {
                "text": "内置工具",
                "link": "/zh/user-guide/local-tools/",
                "collapsed": false,
                "items": [
                  {
                    "text": "文件工具",
                    "link": "/zh/user-guide/local-tools/file-tools"
                  },
                  {
                    "text": "邮件工具",
                    "link": "/zh/user-guide/local-tools/email-tools"
                  },
                  {
                    "text": "搜索工具",
                    "link": "/zh/user-guide/local-tools/search-tools"
                  },
                  {
                    "text": "多模态工具",
                    "link": "/zh/user-guide/local-tools/multimodal-tools"
                  },
                  {
                    "text": "终端工具",
                    "link": "/zh/user-guide/local-tools/terminal-tool"
                  },
                  {
                    "text": "SQL 工具",
                    "link": "/zh/user-guide/local-tools/sql-tools"
                  }
                ]
              },
              {
                "text": "可观测中心",
                "link": "/zh/user-guide/observability"
              },
              {
                "text": "资源管理",
                "link": "/zh/user-guide/resource-management",
                "collapsed": false,
                "items": [
                  {
                    "text": "用户管理",
                    "link": "/zh/user-guide/users-and-permissions#用户管理",
                    "collapsed": false,
                    "items": [
                      {
                        "text": "批量导入用户",
                        "link": "/zh/user-guide/user-import"
                      },
                      {
                        "text": "重置密码",
                        "link": "/zh/user-guide/users-and-permissions#重置密码"
                      },
                      {
                        "text": "删除用户",
                        "link": "/zh/user-guide/users-and-permissions#删除用户"
                      },
                      {
                        "text": "登录与个人信息",
                        "link": "/zh/user-guide/users-and-permissions#登录与注册字段"
                      }
                    ]
                  },
                  {
                    "text": "用户组管理",
                    "link": "/zh/user-guide/users-and-permissions#用户组管理"
                  },
                  {
                    "text": "自定义角色",
                    "link": "/zh/user-guide/users-and-permissions#自定义角色"
                  },
                  {
                    "text": "权限目录与权限点",
                    "link": "/zh/user-guide/users-and-permissions#权限目录与权限点"
                  },
                  {
                    "text": "资源授权",
                    "link": "/zh/user-guide/users-and-permissions#资源授权"
                  }
                ]
              },
              {
                "text": "运维管理",
                "link": "/zh/user-guide/monitor",
                "collapsed": false,
                "items": [
                  {
                    "text": "运维看板",
                    "link": "/zh/user-guide/operations/dashboard"
                  },
                  {
                    "text": "系统配置",
                    "link": "/zh/user-guide/operations/configuration"
                  }
                ]
              },
              {
                "text": "外部平台对接",
                "collapsed": false,
                "items": [
                  {
                    "text": "ModelEngine 对接",
                    "link": "/zh/user-guide/modelengine"
                  },
                  {
                    "text": "Dify 知识库对接",
                    "link": "/zh/user-guide/dify"
                  },
                  {
                    "text": "RAGFlow 知识库对接",
                    "link": "/zh/user-guide/ragflow"
                  },
                  {
                    "text": "昊天 Haotian 知识库对接",
                    "link": "/zh/user-guide/haotian"
                  },
                  {
                    "text": "iData 知识库对接",
                    "link": "/zh/user-guide/idata"
                  },
                  {
                    "text": "AIDP 知识库对接",
                    "link": "/zh/user-guide/aidp"
                  }
                ]
              }
            ]
          },
          {
            text: "开发者指南",
            collapsed: false,
            items: [
              {
                text: "开发者指南",
                collapsed: false,
                items: [
                  { text: "概览", link: "/zh/developer-guide/overview" },
                  { text: "环境准备", link: "/zh/developer-guide/environment-setup" },
                ],
              },
              {
                text: "前端开发",
                collapsed: false,
                items: [
                  { text: "概览", link: "/zh/frontend/overview" },
                ],
              },
              {
                text: "后端开发",
                collapsed: false,
                items: [
                  { text: "概览", link: "/zh/backend/overview" },
                  { text: "API 文档", link: "/zh/backend/api-reference" },
                  {
                    text: "工具集成",
                    collapsed: false,
                    items: [
                      {
                        text: "Nexent 工具",
                        link: "/zh/backend/tools/nexent-native",
                      },
                      {
                        text: "LangChain 工具",
                        link: "/zh/backend/tools/langchain",
                      },
                      { text: "MCP 工具", link: "/zh/backend/tools/mcp" },
                    ],
                  },
                  { text: "提示词开发", link: "/zh/backend/prompt-development" },
                  { text: "版本管理", link: "/zh/backend/version-management" },
                  {
                    text: "技能系统概览",
                    link: "/zh/backend/skills/overview",
                  },
                ],
              },
              {
                text: "文档开发",
                collapsed: false,
                items: [
                  { text: "开发指南", link: "/zh/docs-development" },
                ],
              },
              {
                text: "容器构建与容器化开发",
                collapsed: false,
                items: [
                  { text: "镜像构建", link: "/zh/deployment/docker-build" },
                  { text: "容器开发", link: "/zh/deployment/devcontainer" },
                  {
                    text: "Kubernetes 多副本设计",
                    link: "/zh/deployment/kubernetes-multi-replica-design",
                  },
                ],
              },
              {
                text: "测试",
                collapsed: false,
                items: [
                  { text: "概览", link: "/zh/testing/overview" },
                  { text: "后端测试", link: "/zh/testing/backend" },
                ],
              },
            ],
          },
          {
            text: "第三方集成",
            collapsed: false,
            items: [
              {
                text: "集成概览",
                link: "/zh/integration/",
              },
              {
                text: "资源接入指南",
                link: "/zh/integration/integration-in/overview",
                collapsed: false,
                items: [
                  {
                    text: "MCP 服务接入",
                    link: "/zh/integration/integration-in/mcp",
                  },
                  {
                    text: "Skill 技能接入",
                    link: "/zh/integration/integration-in/skills",
                  },
                  {
                    text: "Agent 智能体接入",
                    link: "/zh/integration/integration-in/agents",
                  },
                ],
              },
              {
                text: "导出与发布指南",
                link: "/zh/integration/integration-out/overview",
                collapsed: false,
                items: [
                  {
                    text: "Agent 导出",
                    link: "/zh/integration/integration-out/agents-export",
                  },
                  {
                    text: "Agent 发布",
                    link: "/zh/integration/integration-out/agents-publish",
                  },
                  {
                    text: "调用 Agent 北向 API",
                    link: "/zh/integration/integration-out/northbound-api",
                  },
                ],
              },
              {
                text: "MCP 生态",
                collapsed: false,
                items: [
                  { text: "概览", link: "/zh/mcp-ecosystem/overview" },
                  {
                    text: "MCP 推荐",
                    link: "/zh/mcp-ecosystem/mcp-recommendations",
                  },
                  {
                    text: "建议场景",
                    link: "/zh/mcp-ecosystem/use-cases",
                  },
                ],
              },
            ],
          },
          {
            text: "SDK 文档",
            collapsed: false,
            items: [
              { text: "概览", link: "/zh/sdk/overview" },
              { text: "基本使用", link: "/zh/sdk/basic-usage" },
              { text: "特性详解", link: "/zh/sdk/features" },
              {
                text: "核心模块",
                collapsed: false,
                items: [
                  { text: "智能体模块", link: "/zh/sdk/core/agents" },
                  { text: "工具模块", link: "/zh/sdk/core/tools" },
                  { text: "模型模块", link: "/zh/sdk/core/models" },
                  { text: "多模态模块", link: "/zh/sdk/core/multimodal" },
                ],
              },
              { text: "性能监控", link: "/zh/sdk/monitoring" },
              { text: "OpenTelemetry 设计", link: "/zh/sdk/opentelemetry-design" },
              { text: "向量数据库", link: "/zh/sdk/vector-database" },
              { text: "数据处理", link: "/zh/sdk/data-process" },
            ],
          },
          {
            text: "社区",
            collapsed: false,
            items: [
              { text: "贡献指南", link: "/zh/contributing" },
              { text: "开源纪念墙", link: "/zh/opensource-memorial-wall" },
              { text: "行为准则", link: "/zh/code-of-conduct" },
              { text: "安全政策", link: "/zh/security" },
              { text: "核心贡献者", link: "/zh/contributors" },
              { text: "许可证", link: "/zh/license" },
            ],
          },
        ],
        socialLinks: [
          {
            icon: "github",
            link: "https://github.com/ModelEngine-Group/nexent",
          },
          { icon: "discord", link: "https://discord.gg/tb5H3S3wyv" },
          { icon: "wechat", link: "http://nexent.tech/contact" },
        ],
      },
    },
  },

  themeConfig: {
    logo: "/Nexent Logo.jpg",
    search: {
      provider: "local",
      options: {
        locales: {
          en: {
            translations: {
              button: {
                buttonText: "Search docs",
                buttonAriaLabel: "Search docs",
              },
            },
          },
          zh: {
            translations: {
              button: {
                buttonText: "搜索文档",
                buttonAriaLabel: "搜索文档",
              },
              modal: {
                displayDetails: "显示详细列表",
                noResultsText: "未找到相关结果",
                resetButtonTitle: "清除查询条件",
                backButtonTitle: "关闭搜索",
                footer: {
                  selectText: "选择",
                  navigateText: "切换",
                  closeText: "关闭",
                },
              },
            },
          },
        },
      },
    },
    socialLinks: [
      { icon: "github", link: "https://github.com/ModelEngine-Group/nexent" },
    ],
  },
});
