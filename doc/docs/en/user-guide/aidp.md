# AIDP Integration

You can connect Nexent to Huawei AI Data Platform (AIDP) during deployment or configure an independent AIDP search tool for one agent.

## Connect AIDP during deployment

To create and manage AIDP knowledge bases in Nexent, follow [Connect to AIDP before installation](../quick-start/aidp-setup.md). After deployment, [create a knowledge base and import files](./aidp-knowledge.md) in **Knowledge Base Configuration**, then [configure retrieval for an agent](./agent-configuration/aidp-retrieval.md). To share terms and ranking rules across knowledge bases, link them to an [ontology](./ontology.md).

## Configure independent search for one agent {#tool}

To let one agent search existing AIDP knowledge bases, use **Independent AIDP Search**. The service address, access key and knowledge base selection apply only to this tool. First [create an access key](../quick-start/aidp-setup.md#key) in the target AIDP service.

1. Open the agent in **Agent Configuration** and expand **Tool management**.
2. Click **Add a tool** and select **Independent AIDP Search** from the local tools.
3. Click **Configure** beside the tool and enter the following settings.

   | Setting | What to enter |
   | --- | --- |
   | AIDP server URL | Enter a service address starting with `http://` or `https://`. Exclude account names and passwords from the address. |
   | AIDP API key | Enter the access key value created for this service. |
   | Tenant ID | Enter `aidp` for this release. |
   | Knowledge bases | Click **Sync** to load the list. Select up to 10 knowledge bases the agent needs to consult. |

4. To adjust retrieval methods and ranking, expand **Retrieval settings**. See [Choose a retrieval method](./agent-configuration/aidp-retrieval.md#methods) for details.
5. In **Test Tool**, enter a question in `query`. To specify the knowledge bases for this test, enter their identifiers in `index_names`. Click **Run test**.
6. Check **Test Result** for relevant passages from the selected knowledge bases. Click **Save configuration**.
