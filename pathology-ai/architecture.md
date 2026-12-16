# 🏗️ 架构与调用关系图

## 系统架构概览

```
┌─────────────────────────────────────────────────────────────────┐
│                         用户界面 (Frontend)                       │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────────────────┐  │
│  │  聊天界面    │  │ 医学可视化  │  │  诊断模拟游戏界面        │  │
│  └─────────────┘  └─────────────┘  └─────────────────────────┘  │
└────────────────────────────┬────────────────────────────────────┘
                             │
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                      Nexent Runtime                              │
│  ┌─────────────────────────────────────────────────────────────┐│
│  │              病理学AI助手 (Agent ID: 13)                     ││
│  └─────────────────────────────────────────────────────────────┘│
└────────────────────────────┬────────────────────────────────────┘
                             │
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                        MCP 工具层                                │
│  ┌──────────────────────┐  ┌──────────────────────────────┐     │
│  │      内置工具         │  │        自定义医疗工具         │     │
│  │  • knowledge_search  │  │  • chain_of_diagnosis        │     │
│  │  • tavily_search     │  │  • evaluate_confidence       │     │
│  │  • analyze_image     │  │  • diagnosis_game            │     │
│  └──────────────────────┘  └──────────────────────────────┘     │
└────────────────────────────┬────────────────────────────────────┘
                             │
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                        数据层                                    │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────────────────┐  │
│  │ PostgreSQL  │  │Elasticsearch│  │    病理图片服务器        │  │
│  └─────────────┘  └─────────────┘  └─────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
```

---

## 工具调用关系图 (Mermaid)

```mermaid
flowchart TD
    subgraph User["👤 用户"]
        Q[用户提问]
    end

    subgraph Agent["🤖 病理学AI助手 Agent ID:13"]
        A[接收问题]
        B{判断问题类型}
    end

    subgraph BuiltIn["📦 内置工具"]
        KB[knowledge_base_search<br/>内部知识库 60%]
        TS[tavily_search<br/>外部搜索 40%]
        AI[analyze_image<br/>图片分析]
    end

    subgraph Medical["🏥 医疗诊断工具"]
        COD[chain_of_diagnosis<br/>5步诊断推理链]
        CONF[evaluate_diagnosis_confidence<br/>置信度评估]
        IMG[search_pathology_images<br/>病理图片搜索]
        GUIDE[generate_medical_guide<br/>就医指南]
    end

    subgraph Game["🎮 诊断模拟游戏"]
        START[start_diagnosis_game<br/>启动游戏]
        ACTION[diagnosis_action<br/>问诊/体检/检查/诊断]
    end

    subgraph Visual["📊 医学可视化工具"]
        KG[generate_knowledge_graph<br/>知识图谱]
        FLOW[generate_diagnosis_flow<br/>诊断流程图]
        CHART[generate_medical_chart<br/>统计图表]
        RADAR[generate_radar_chart<br/>雷达图]
        TL[generate_timeline<br/>时间线]
        GANTT[generate_gantt_chart<br/>甘特图]
        QUAD[generate_quadrant_chart<br/>象限图]
        STATE[generate_state_diagram<br/>状态图]
        SANKEY[generate_sankey_diagram<br/>桑基图]
    end

    Q --> A
    A --> B
    B -->|医学问答| KB
    B -->|医学问答| TS
    B -->|图片分析| AI
    B -->|诊断分析| COD
    B -->|诊断游戏| START
    B -->|可视化| KG
    B -->|就医咨询| GUIDE
    
    KB --> R[生成回答]
    TS --> R
    AI --> R
    COD --> CONF --> R
    START --> ACTION --> R
    KG --> R
    FLOW --> R
    CHART --> R
    RADAR --> R
    TL --> R
    GANTT --> R
    QUAD --> R
    STATE --> R
    SANKEY --> R
    IMG --> R
    GUIDE --> R
```

---

## 完整工具调用流程图

```mermaid
flowchart LR
    subgraph Input["输入"]
        U[用户问题]
    end

    subgraph Process["处理流程"]
        U --> Agent[病理学AI助手]
        Agent --> Parse{解析意图}
        
        Parse -->|知识查询| Search["双重检索"]
        Parse -->|诊断请求| Diag["诊断分析"]
        Parse -->|游戏请求| Game["诊断游戏"]
        Parse -->|可视化| Viz["图表生成"]
        Parse -->|就医咨询| Guide["就医指南"]
        
        Search --> KB[内部知识库]
        Search --> Web[外部搜索]
        
        Diag --> CoD[CoD推理链]
        CoD --> Eval[置信度评估]
        
        Game --> Start[启动游戏]
        Start --> Action[执行动作]
        
        Viz --> Charts[9种图表工具]
    end

    subgraph Output["输出"]
        KB --> Merge[结果融合]
        Web --> Merge
        Eval --> Merge
        Action --> Merge
        Charts --> Merge
        Guide --> Merge
        Merge --> Response[AI回答]
    end
```

---

## 诊断游戏流程图

```mermaid
flowchart LR
    A[启动游戏] --> B[问诊阶段]
    B --> C[体格检查]
    C --> D[辅助检查]
    D --> E[给出诊断]
    E --> F[评分反馈]
```

---

## Chain-of-Diagnosis 流程

```mermaid
flowchart TD
    INPUT[输入症状] --> S1[Step1: 症状分析]
    S1 --> S2[Step2: 病史关联]
    S2 --> S3[Step3: 鉴别诊断]
    S3 --> S4[Step4: 检查建议]
    S4 --> S5[Step5: 初步结论]
    S5 --> EVAL[置信度评估]
    EVAL --> OUTPUT[诊断报告]
```

---

## 前端组件调用关系

```mermaid
flowchart TD
    subgraph Chat["聊天界面"]
        CI[chatInterface.tsx]
        MD[markdownRenderer.tsx]
    end

    subgraph MedViz["医学可视化组件"]
        MVP[MedicalVisualizationPanel]
        PIG[PathologyImageGallery]
        DCC[DiagnosisConfidenceCard]
        ST[SourceTag]
    end

    subgraph Services["服务层"]
        CS[conversationService.ts]
    end

    CI --> MD
    MD -->|渲染Mermaid| MVP
    MD -->|渲染图片| PIG
    MD -->|渲染置信度| DCC
    MD -->|渲染来源| ST
    MD -->|[btn:xx]按钮| BTN[ClickableOption]
    
    CI --> CS
    CS -->|deleteAll| API[后端API]
```

---

## MCP工具注册关系

```mermaid
flowchart TD
    subgraph MCP["FastMCP框架"]
        LMS[local_mcp_service.py]
    end

    subgraph Decorator["@local_mcp_service.tool 装饰器"]
        D1[医疗诊断工具 x4]
        D2[诊断游戏工具 x2]
        D3[可视化工具 x9]
    end

    subgraph Runtime["Nexent Runtime"]
        Agent[病理学AI助手]
    end

    LMS --> D1
    LMS --> D2
    LMS --> D3
    
    D1 --> Agent
    D2 --> Agent
    D3 --> Agent
```

---

## 数据流向图

```mermaid
flowchart LR
    subgraph Input["用户输入"]
        Text[文本问题]
        Image[病理图片]
        Click[按钮点击]
    end

    subgraph Process["Agent处理"]
        Text --> Agent[病理学AI助手]
        Image --> Agent
        Click --> Agent
        
        Agent --> Tools[MCP工具]
        Tools --> KB[(知识库)]
        Tools --> Web((互联网))
        Tools --> ImgDB[(图片库)]
    end

    subgraph Output["输出"]
        KB --> Response
        Web --> Response
        ImgDB --> Response
        Response[AI回答] --> Render[前端渲染]
        Render --> Markdown[文本/表格]
        Render --> Mermaid[图表]
        Render --> Images[图片]
        Render --> Buttons[交互按钮]
    end
```

---

## 文件修改清单

### 后端修改

| 文件 | 类型 | 说明 |
|------|------|------|
| `backend/tools/mcp/local_mcp_service.py` | 新增 | 15个医疗MCP工具 |

### 前端修改

| 文件 | 类型 | 说明 |
|------|------|------|
| `frontend/components/medical-visualization/PathologyImageGallery.tsx` | 新增 | 病理图片画廊 |
| `frontend/components/medical-visualization/DiagnosisConfidenceCard.tsx` | 新增 | 置信度卡片 |
| `frontend/components/medical-visualization/SourceTag.tsx` | 新增 | 来源标签 |
| `frontend/components/medical-visualization/MedicalVisualizationPanel.tsx` | 修改 | 去除硬编码 |
| `frontend/components/ui/markdownRenderer.tsx` | 修改 | [btn:xx]按钮解析 |
| `frontend/app/[locale]/chat/components/chatLeftSidebar.tsx` | 修改 | 清空对话按钮 |
| `frontend/services/conversationService.ts` | 修改 | deleteAll方法 |

### 配置文件

| 文件 | 说明 |
|------|------|
| `docker/update_prompt_btn.sql` | Agent提示词配置 |
