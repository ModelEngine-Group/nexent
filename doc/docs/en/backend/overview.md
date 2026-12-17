# Backend Architecture Overview

Nexent's backend is built with FastAPI and Python, providing a robust and scalable API platform for AI agent services.

## Technology Stack

- **Framework**: FastAPI
- **Language**: Python 3.11+
- **Database**: PostgreSQL + Redis + Elasticsearch (Elasticsearch also handles vector retrieval and memory indexing)
- **File Storage**: MinIO
- **Task Queue**: Celery + Ray
- **AI Framework**: smolagents (located in `sdk/nexent/`, the backend calls it through the SDK)
- **Vector Database**: Elasticsearch

## Directory Structure

```
backend/
├── contracts/
├── ext_components/
├── gateway/
│   ├── exposure/
│   ├── proxy/
│   ├── security/
│   └── utils/
├── management/
│   ├── api/
│   ├── db/
│   ├── maintenance/        # offline_recovery.py
│   └── services/
│       ├── agent/nl2agent/
│       ├── evaluation/
│       ├── model/          # configs/model_catalog.json, migrate_model_outlets.py
│       └── ...
├── mcp/
├── agentos/
├── ops/
├── permission/
│   └── identity/
├── plugins/memory/
├── runtime/
└── tools/
    ├── langchain/
    └── mcp/

deploy/common/bootstrap/
├── account.py
└── import_env_system_config.py

infrastructure/
├── file_processing/assets/
├── model_catalog_loader.py
├── voice/assets/
└── ...

web/
├── client.py
├── logging.py
├── rotating_file_handler.py
└── server/
```

Management groups API, service and database modules by domain. The development clock is API-only. Northbound routes use existing domain repositories. Schema definitions and model registration live in the database layer.

## Architecture Responsibilities

### **Application Layer (apps)**
- API route definitions
- Request parameter validation
- Response formatting
- Authentication and authorization

### **Service Layer (services)**
- Core business logic implementation
- Data processing and transformation
- External service integration
- Business rule enforcement

### **Data Layer (database)**
- Database operations and ORM models
- Data access interfaces
- Transaction management
- Data consistency and integrity

### **Agent Layer (agents)**
- AI agent core logic and execution
- Tool calling and integration
- Reasoning and decision making
- Agent lifecycle management

### **Utility Layer (utils)**
- Common utility functions
- Configuration management
- Logging and monitoring
- Thread and process management

## Core Services

### Agent Management
- Agent creation and configuration
- Execution lifecycle management
- Tool integration and calling
- Performance monitoring

### Conversation Management
- Message handling and storage
- Context management
- History tracking
- Multi-tenant support

### Knowledge Base
- Document processing and indexing
- Vector search and retrieval
- Document summarization and clustered summaries

### File Management
- Multi-format file processing
- MinIO storage integration
- Batch processing capabilities
- Metadata extraction

### Model Integration
- Multiple model provider support
- Health monitoring and failover
- Load balancing and caching
- Performance optimization

## Data Flow Architecture

### 1. User Request Flow
```
User Input → Frontend Validation → API Call → Backend Routing → Business Service → Data Access → Database
```

### 2. AI Agent Execution Flow
```
User Message → Agent Creation → Tool Calling → Model Inference → Streaming Response → Result Storage
```

### 3. Knowledge Base File Processing Flow
```
File Upload → Temporary Storage → Data Processing → Vectorization → Knowledge Base Storage → Index Update
```

### 4. Real-time File Processing Flow
```
File Upload → Temporary Storage → Data Processing → Agent → Response
```

### 5. Backend Request Processing Sequence Diagram

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant F as React Web application
    participant A as App layer (apps)
    participant S as Service layer (services)
    participant G as Agent layer (agents) & SDK
    participant D as Data layer (database)

    U->>F: Initiates an operation or asks a question
    F->>A: Browser API request via Nginx and Gateway (/api)
    A->>A: Parameter validation, authentication, and tenant isolation
    A->>S: Invokes business logic
    S->>D: Reads/writes business data
    D-->>S: Returns data
    S->>G: Builds the agent context and executes
    G->>G: Tool calls and model inference
    G-->>S: Streams output results
    S-->>A: Business result or streaming channel
    A-->>F: HTTP response (SSE streaming for conversations)
    F-->>U: Renders the answer
```

## Deployment Architecture

### Container Services
- **nexent-config**: Config/edit-time service (port 5010)
- **nexent-runtime**: Runtime service (port 5014)
- **nexent-mcp**: MCP service (SSE port 5011, management API port 5015)
- **nexent-northbound**: Northbound open API service (port 5013)
- **nexent-postgresql**: Database (port 5434)
- **nexent-elasticsearch**: Search engine (port 9210)
- **nexent-minio**: Object storage (port 9010)
- **nexent-redis**: Cache service (port 6379)

### Optional Services
- **nexent-openssh-server**: SSH server for Terminal tool (port 2222)

## Development Setup

### Environment Setup
```bash
cd backend
uv sync --extra data-process --extra test
```

### Service Startup

Run these commands from the repository root.
```bash
export PYTHONPATH="$PWD/backend"
python -m gateway.launcher
python -m ops.launcher
python -m management.launcher         # Config service
python -m runtime.launcher        # Runtime service
python -m backend.mcp.launcher            # MCP service
```

## Performance and Scalability

### Async Architecture
- Based on asyncio for high-performance async processing
- Thread-safe concurrent processing mechanisms
- Optimized for distributed task queues

### Caching Strategy
- Multi-layer caching for improved response speed
- Redis for session and temporary data
- Elasticsearch for search result caching

### Load Balancing
- Intelligent concurrent limiting
- Resource pool management
- Auto-scaling capabilities

For detailed backend development guidelines, see the [Developer Guide](../developer-guide/overview).

For skill development and management, see the [Skills System Documentation](./skills/index).