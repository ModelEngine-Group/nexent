# Operations Dashboard

Use the **Operations dashboard** to see how a tenant uses agents, models, skills, and MCP services. Start on **Overview** to check resource counts, daily activity, and token usage by user. Then open a resource tab to identify which agent, model, skill, or service accounts for a change in volume, failures, or response time.

**Access depends on your role and dashboard read permission.** With that permission, a super administrator (SU) can view all tenants together or select one tenant. An operations user (OPS) assigned to a tenant can view that tenant's data. After signing in, select **Operations dashboard** in the left navigation. If the entry is missing or access is denied, ask your administrator to check your permissions. See [Users and Permissions](../users-and-permissions).

## Overview

Check the tenant shown above the charts. Choose **Last 7 days** (the default), **Last 30 days**, or **Custom**. Both presets include today in UTC. A custom range includes both dates and can span up to 366 days. Switching tenants keeps the date range and clears the previous group, resource, and tool selections.

![Overview with resource counts, four daily activity charts, and execution latency percentiles](../assets/operations-dashboard/overview-page.png)

| Metric | Meaning | Calculation |
| --- | --- | --- |
| Total agents, Total models, Total MCP services, Installed skills | Resources currently visible in the selected scope | Counts current directory entries by resource type. The skill count includes installed skills. |
| Agent executions, Model requests, MCP tool calls, Skill uses | Daily activity for each resource type | Totals each type of activity by calendar day. A single agent execution can make several model requests or tool calls. |
| User Token usage | Input, output, and total tokens attributed to a user | Sums each reported token field separately by user and date. |
| Token reporting coverage | How many eligible requests contributed usage data | Requests that reported usage divided by eligible requests. A value of 8/10 means the totals reflect eight reports. |
| Latency percentiles (ms) | Typical and slower response times for the selected operation | Uses valid duration samples to calculate P50, P95, and P99. A P95 time to first token of 2,000 ms means about 95% of sampled requests returned their first token within two seconds. |
| Share of compressed turns, Applied compactions | How often context compaction occurred during conversations | The share is turns with compaction divided by turns with known statistics. Two compactions in one turn count as one compressed turn and two applied compactions. |
| Token savings amount and estimated savings rate | Estimated reduction in context size | For each turn, uses the latest valid compaction and sums the differences between before and after token estimates. The rate divides that sum by the total before compaction for the same samples. |

To inspect an individual user's usage, select one tenant and click a username under **User Token usage**. The detail panel shows totals for the period and a daily breakdown of tokens, model requests, and reporting coverage. Use the group filter in this table to select users by membership. The overview latency and compaction panels continue to use the tenant and date range.

## Agents

With **All agents** selected, switch between **Calls**, **Success rate**, and **Token** independently in **Call trend** and **Agent rankings**. To focus on one agent, search for its name or variable name in **Agent details** and select **View statistics**. The group filter here selects agents by resource ownership.

![Agents tab showing call totals, success rate, daily calls, rankings, and agent details](../assets/operations-dashboard/agent-page.png)

| Metric | Meaning | Calculation |
| --- | --- | --- |
| Current agents | Agents in the current directory | Counts agent entries in the tenant scope, independently of the reporting dates and group filter. |
| Calls | Number of agent executions | Counts each main or child execution once, including cancelled, ongoing, and unknown-outcome executions. |
| Call success rate | Share of executions with a confirmed outcome that succeeded | Successes divided by successes plus failures. Confirmed timeouts count as failures. Eight successes and two cancellations give ten calls and a success rate of 8/8, or 100%. |
| Token usage | Model usage attributed to the selected executions | Sums reported total tokens from associated model requests. |
| Average first-answer latency, Average execution latency (ms) | Time from execution start to the first answer or to completion | For each measure, divides the sum of recorded durations by its valid sample count. The corresponding percentiles use the same measure's duration distribution. |

## Models

In **Call trend**, select **Requests** or **Token** and compare it with **Error rate trend** for the same dates. For a single model, find its row in **Model details** and select **View statistics**.

![Models tab comparing daily request volume and error rate above the model details table](../assets/operations-dashboard/model-page.png)

| Metric | Meaning | Calculation |
| --- | --- | --- |
| Current models | Models visible in the current directory | Counts model entries in the tenant scope. |
| Model requests | Requests made to models | Counts each recorded request once. One agent execution can make several requests. |
| Error rate | Share of requests with a confirmed outcome that failed | Failed requests divided by successful plus failed requests. |
| Token usage | Tokens used by the selected model requests | Sums reported total tokens. Requests with missing usage still contribute to the request count. |
| Average request latency, Average time to first token (ms) | Time to finish a request or receive the first output token | Request latency averages recorded durations for successful or failed requests. Time to first token averages requests with a recorded first-token time. |
| Token generation rate (tokens/s) | Average speed at which a model generated output tokens | Sums recorded per-request generation rates and divides by the number of requests with a rate. |

When users report a slow first answer, find the agent's model on **Agents**. On **Models**, compare time to first token over the same dates using the same percentile, and check the valid sample counts. A shared model's statistics include requests from other agents in the selected scope.

## Skill

Use **Top 5 Skills by usage** to identify frequently used skills. To inspect a skill outside the ranking, search by name in **Skill details** and select **View statistics** to see daily usage.

![Skill tab showing the current skill count, daily usage, top five skills, and individual skill details](../assets/operations-dashboard/skill-page.png)

| Metric | Meaning | Calculation |
| --- | --- | --- |
| Current Skill count | Skills visible in the current directory | Counts each skill entry once. |
| Skill usage | Agent executions that used a given skill during the period | Counts each skill once per execution. Triggering the same skill again in that execution still counts as one use. Using it in another execution counts again. |
| Skill usage trend, Top 5 Skills by usage | Daily usage and the most frequently used skills | The trend totals uses by day. The ranking totals uses per skill across the period and shows the five highest counts. |

## MCP

Find a service under **Top 5 services by calls** or **MCP service details**, then select **View statistics**. In the service view, open **Tool details** to inspect an individual tool. In the example below, the tenant has seven services and one recorded tool call. The service table attributes that call to **analyze-image**.

![MCP tab showing a single tool call on December 28 and the service responsible for it](../assets/operations-dashboard/mcp-page.png)

| Metric | Meaning | Calculation |
| --- | --- | --- |
| Current MCP service count, Tool count | Services in the current directory and tools in the selected service | Counts service entries. After you select a service, counts its tool entries. |
| Active tool count | Distinct tools used during the period | Counts each tool with a recorded call once per service, regardless of how many times it ran. |
| Tool calls | Calls to the selected service or tool | Counts each invocation once. A service total includes calls to all its tools. |
| Top 5 services by calls, Top 5 tools by calls | Most frequently called services or tools | Totals calls by service or tool and displays the five highest counts. |
| Average call duration, Call duration percentiles (ms) | Time spent executing tool calls | The average divides the sum of valid durations by the valid sample count. Percentiles use the distribution of those durations. |

For partial coverage, check how many days or samples contributed to the result. A gap in a latency chart means the dashboard has no usable duration details for that date. For **Stale data**, check **Data as of**. If the selected dates have no published statistics, change the range or select **Refresh** after the next update.
