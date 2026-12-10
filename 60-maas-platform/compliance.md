# Compliance architecture: turning obligations into platform capabilities

**English** · [简体中文](compliance.zh-CN.md)

[Back to overview](README.md) · [Gateway-domain change scope](gateway-scope.md) · [LiteLLM source and docs analysis](litellm-analysis.md) · [Content compliance technical design (Chinese only)](content-compliance.zh-CN.md)

> Status: review draft. This is an engineering design and **not legal advice**. The obligations cited here follow the interpretation of legal counsel and the local regulator.
> Which licences and filings are needed is covered in [analysis section 8.5](litellm-analysis.md#85-qualifications-for-selling-tokens-in-china-to-be-confirmed-by-legal); this document covers what the platform must **build** to meet those obligations and keep evidence.

## 1. Why a separate compliance layer

In the original design, compliance only appeared in a few scattered places:

| Existing compliance point | Where |
|---|---|
| Prompts and responses are not stored by default | [Architecture · data model](architecture.md#data-model), [operating lesson 10](operations.md#lesson-10-compliance-shapes-metering) |
| Fallback chains must not cross a data-compliance boundary; external models need written approval | [Governance · fallback and failover](governance.md#fallback-and-failover), [model release](model-lifecycle.md) |
| Content-safety guardrails | [Application architecture](app-architecture.md), [change scope 5.8](gateway-scope.md#58-security-and-compliance-for-external-access) |
| One data-compliance item on the go-live checklist | [Governance · go-live checklist](governance.md#go-live-checklist) |

These only cover "data is not stored or sent where it should not be". Once tokens are sold externally, several new kinds of obligation appear: customer real-name verification, handling and recording violating content, labeling generated content, log retention, complaints and reports, and cooperating with regulatory inspections.
They share three traits, which is why they are designed as a layer of their own:

1. **They cut across every layer**: one obligation usually needs the gateway, control plane, data layer and operating processes to work together.
2. **They need evidence**: doing it is not enough; records must be available for MLPS assessment, filing reviews and customer audits.
3. **They conflict with each other**: for example "do not retain user input" versus "keep records of handling violating content". The boundary has to be settled in the design.

## 2. Where the obligations come from

| Source | Main obligations (summarised from an engineering view) |
|---|---|
| Cybersecurity Law | Multi-Level Protection Scheme (MLPS); network logs retained for **at least six months** |
| Data Security Law, Personal Information Protection Law | Data classification; lawful and minimal processing of personal information; cross-border data rules |
| Interim Measures for Generative AI Services | Filing or registration; no unlawful retention of input and usage records that identify users; prompt handling and reporting of illegal content; a complaint and report mechanism |
| Provisions on Deep Synthesis | Algorithm filing (including technical supporters); **real-identity verification** of users; handling illegal content and keeping records |
| Measures for Labeling AI-Generated Content (in force from 1 September 2025) and the supporting national standard | Explicit and implicit labels on generated content |
| Customer contracts | No training on customer data; retention periods; data location; SLA; audit cooperation |
| Group internal policies | Data classification, access approval, internal audit |

## 3. What the compliance layer contains

The layer has eight capabilities. Each states what it does, which layer it lands in, and what evidence it leaves.

### C1 Licences and model compliance status

| What | Where | Evidence |
|---|---|---|
| Track the compliance status of every externally offered model: filed, registered, internal only, pending | A `compliance_status` field in the control-plane model registry | Mapping of models to filing or registration numbers |
| **A compliance gate on model release**: a model that is not filed or registered is invisible to external tenants | The [model release](model-lifecycle.md) gates; enforced in the gateway with `async_filter_listed_models` and model access groups | Gate result in the release record |
| Show filing or registration numbers in the portal and console | Developer portal | Page screenshots |

### C2 Customer onboarding and real-name verification

| What | Where | Evidence |
|---|---|---|
| External customers complete company verification before activation: unified social credit code, business licence, identity of the operator | Control-plane onboarding; **the gateway issues no external key to an unverified tenant** | Verification records |
| Sign the service agreement and acceptable use policy (AUP) | Control-plane onboarding | Signature records |
| Trial tenants are limited in amount and time | Gateway budgets and key expiry (`trial` tenant class) | Configuration records |

### C3 Content safety and violation handling

| What | Where | Evidence |
|---|---|---|
| Input and output moderation: keyword filtering plus a moderation model | Gateway guardrails; forced on for external tenants (`async_pre_call_hook` decides by `tenant_class`) | Guardrail hit statistics |
| Violation handling: block the request, alert, throttle or block the key by rule | Guardrails + control plane | Handling records |
| **Violation evidence store**: keeps **only the request and response that hit a guardrail**, for handling and reporting | Separate storage, separate permissions, its own retention; never in ordinary logs | Evidence records and access logs |
| Process for reporting to the regulator | Operations process | Report records |

The technical design of the moderation pipeline, streaming moderation, evidence schema and enforcement engine is in sections 4 to 6 of the [content compliance technical design](content-compliance.zh-CN.md) (Chinese only, because it targets Chinese regulation).

### C4 Labeling generated content

| What | Where | Evidence |
|---|---|---|
| Implicit label: "AI-generated" metadata in the API response, for example a platform response header or body field carrying the provider name and request ID | Gateway `async_post_call_response_headers_hook`, or the ASGI middleware in [analysis 7.2](litellm-analysis.md#72-how-to-remove-them) | Contract-test snapshots |
| Explicit label: the platform offers a notice that is on by default; a customer may turn it off after signing an addendum and then labels content in its own UI | Gateway output stage + contract | Audit of the switch, contract clauses |
| Metadata labels in generated files (images, audio) | Designed when multimodal output is offered | — |

The exact labeling method follows the national standard and legal advice. The technical design is in section 8 of the [content compliance technical design](content-compliance.zh-CN.md#8-生成内容标识) (Chinese only).

### C5 Data protection and privacy

| What | Where | Evidence |
|---|---|---|
| Classify data: request content, usage metadata, customer records, audit records, violation evidence, each with its own level | Design document + storage configuration | Classification list |
| **No content stored by default**: `turn_off_message_logging`, and keep `store_prompts_in_spend_logs` off | Gateway configuration | Configuration baseline and inspection records |
| No training on customer data | Contract + no path on the platform from production traffic to training data | Data-flow diagram |
| Data residency: external customer data is processed only in China; fallback chains never route to overseas models | Routing configuration + configuration validation rules | Validation results |
| Personal information: usage records hold no end-user personal information; user identifiers passed by customers are hashed | Metering callback | Field list |

### C6 Log retention and audit

| What | Where | Evidence |
|---|---|---|
| **Network logs kept at least six months**: access logs with metadata only (time, tenant, key, source IP, model, status code, request ID) | Log pipeline + object-storage archive | Retention policy and spot checks |
| Admin audit: key issue and revoke, tenant and budget changes, model listing and delisting, configuration changes | Recorded centrally by the control plane (LiteLLM audit logs need the enterprise edition, see [analysis 5.1](litellm-analysis.md#51-decide-on-the-enterprise-edition-first)) | Audit log |
| Tamper-resistant audit logs: append-only, stored apart from the business database | Separate storage | Storage configuration |
| Export evidence on request from a regulator or customer | Control-plane export | Export records |

### C7 Complaints, reports and emergencies

| What | Where | Evidence |
|---|---|---|
| A public complaint and report channel with handling time limits | Portal + operations process | Ticket records |
| Emergency actions: block a key, take a model offline, close the external entry, each in one step | Control plane calls the gateway admin API; the external entry has its own switch | Drill records |
| Security-incident reporting process | Operations process | Report records |

Technical details of complaint tickets and emergency switches are in section 7 of the [content compliance technical design](content-compliance.zh-CN.md#7-投诉举报) (Chinese only).

### C8 Security assurance (MLPS)

Most MLPS technical requirements are already spread across the layers in the [change scope](gateway-scope.md). This is only a cross-reference:

| MLPS concern | Where it lands |
|---|---|
| Identification and authentication | Application keys, enterprise SSO, MFA for administrators |
| Access control | Tenant isolation, model access groups, admin APIs only on the internal network |
| Security audit | C6 |
| Intrusion prevention | Enterprise perimeter, entry checks, network zoning (L0, L1) |
| Data integrity and confidentiality | Encryption in transit, key custody, database encryption |
| Backup and recovery | PostgreSQL primary/standby and point-in-time recovery (L2) |

## 4. Conflicts between obligations, and where the boundary is

| Conflict | Boundary |
|---|---|
| "No unlawful retention of user input" versus "keep records of handling violations" | Nothing is stored by default; **only the request that hit a guardrail** goes to the evidence store, with its own permissions and retention |
| "Keep network logs six months" versus "data minimisation" | Keep metadata only, no content; customer-supplied user identifiers are hashed |
| "Metering must be accurate" versus "no content stored" | Meter by the usage the engine reports, which needs no content; when usage is missing, estimate with a calibrated model ([operating lesson 10](operations.md#lesson-10-compliance-shapes-metering)) |
| "Debugging needs content" versus "no content stored" | Debug from metadata and hop logs; when content is truly needed, turn on capture temporarily, for a limited time and scope, with the customer's written consent |

## 5. Where the compliance layer lands

| Capability | Control plane | Gateway (LiteLLM and extensions) | Data layer | Operations |
|---|---|---|---|---|
| C1 Licences and model status | Status field, release gate | Catalog filtering | — | Filing materials |
| C2 Onboarding and real name | Verification, agreement signing | No external key for unverified tenants | Customer records (encrypted) | Review |
| C3 Content safety and handling | Throttle, block | Guardrails | Evidence store | Handling and reporting |
| C4 Content labeling | — | Response metadata | — | Contract clauses |
| C5 Data protection | Classification list | No content stored, residency routing | Encryption, residency | Inspection |
| C6 Logs and audit | Admin audit | Access logs | Archive, tamper resistance | Spot checks |
| C7 Complaints and emergencies | One-step block and delist | External entry switch | — | Tickets, drills |
| C8 MLPS | Access approval | Authentication, access control | Backup and recovery | Assessment |

The gateway extensions that this adds or changes are reflected in the [change scope](gateway-scope.md): forced guardrails for external tenants, an admission check for unverified tenants, implicit-label response metadata, writes to the evidence store, and access-log fields.

## 6. Phases

| Phase | Compliance goal | Includes |
|---|---|---|
| P0 internal launch | Internal compliance | C5 no content stored, data classification; C6 access-log retention and admin audit; C8 graded as an internal system |
| P2 must be complete **before** external access opens | Lawful external service | Licences in place (see analysis 8.5); C1 compliance gate; C2 real name and agreements; C3 forced guardrails, evidence store, handling process; C4 labels; C6 evidence export; C7 complaint channel and emergency switches; C8 assessed as an external system |
| Ongoing | No regression | Inspect compliance settings (for example whether `turn_off_message_logging` was changed); an emergency drill every quarter; review when regulations change |

**Rule**: the external entry stays closed until every P2 compliance item is complete.

## 7. Open questions

1. Which legal entity operates the external service: the group itself or a subsidiary? Licences, agreements and log-retention duties all follow that entity.
2. Retention period of the violation evidence store, and who may view it.
3. Whether content capture for debugging may be turned on temporarily with the customer's written consent.
4. Whether moderation uses a self-built model or a third-party service (with a third party, request content is sent to it during moderation, so cross-boundary data flow must be assessed).
