# Reference clause library

Original model policy language used by the Implementer when it drafts remediation sections.
Each clause is retrieved by hybrid search and cited by its ID. This is drafting guidance for a
portfolio application. It is not licensed framework text, legal advice or an audit opinion.

Format of each entry: `## ID | Title | Control IDs`, followed by the clause text.

## KB-CM-01 | Change authorization and approval | CC8.1
Every change to a production system must be raised as a change request before work starts. The request records the business reason, the systems affected and the requester. A change may be deployed only after change approval by the Change Advisory Board or a delegated approver who is not the person implementing the change. Approval records are retained for at least twelve months.

## KB-CM-02 | Testing and rollback | CC8.1
Each authorized change must be tested in a non production environment and the test results attached to the change ticket before deployment. Every change request must include a rollback plan that states the trigger for rollback, the steps and the owner. Deployment and post implementation review records are retained as evidence.

## KB-CM-03 | Emergency changes | CC8.1, CC7.4
An emergency change may be deployed without prior board approval only to restore service or contain a security incident. It must be approved by the on call manager, logged as an emergency change and reviewed retrospectively by the Change Advisory Board within five working days.

## KB-RA-01 | Risk assessment of changes | CC3.2, CC3.4
Each change request must include a documented risk assessment that records likelihood, impact, a risk rating and a named risk owner. Changes rated high risk require an impact assessment and sign off from the risk owner before approval. The risk register is updated when a change introduces or alters a risk.

## KB-AC-01 | Least privilege and segregation of duties | CC6.1
Access to production systems follows least privilege and is limited to roles with a documented business need. Segregation of duties must be maintained so that the person who develops a change cannot approve or deploy it alone. Production access is granted through approved roles and a periodic access review is performed at least quarterly.

## KB-AC-02 | Access requests and provisioning | CC6.2
New access is granted only through an access request that carries manager approval. Each user receives a unique identity and multi-factor authentication is required for privileged and remote access. Provisioning records are retained in the identity platform.

## KB-AC-03 | Access removal | CC6.3
When a person leaves or changes role, access removal must be completed within one working day of the termination or role change notice. Human resources and identity records are reconciled monthly and exceptions are tracked to closure.

## KB-MON-01 | Logging and monitoring of changes | CC7.2
All production changes must be recorded in a change log and system activity captured in an audit log. Monitoring and alerting rules must detect unauthorized or failed changes. Logs are retained for at least twelve months and reviewed by the security operations owner, with escalation of anomalies.

## KB-IR-01 | Security event triage | CC7.3
Detected security events are triaged against a severity classification within defined time limits. Triage records capture the event, the evidence preserved, the severity assigned and the decision on whether to declare an incident.

## KB-IR-02 | Incident response | CC7.4
The organization maintains an incident response procedure with named roles. A confirmed incident, including a major incident caused by a change, requires containment, investigation, stakeholder communication and resolution. An emergency change raised during an incident follows the emergency change procedure. The procedure is tested at least annually.

## KB-IR-03 | Recovery and lessons learned | CC7.5
After an incident, recovery is validated before service is declared restored. A post incident review is held within ten working days and lessons learned are recorded as corrective actions with owners and deadlines.

## KB-VR-01 | Vendor and third party risk | CC9.2
Vendors are tiered by the data and services they handle. Due diligence is completed before onboarding, contracts carry security clauses, and supplier monitoring is performed at least annually for critical vendors. Vendor risk findings are tracked to closure.

## KB-RM-01 | Risk treatment and acceptance | CC9.1
Each identified risk has a risk treatment decision, a mitigation plan with an accountable owner and due date, and a documented residual risk. Risk acceptance requires approval from the risk owner at the level set by the risk appetite statement.

## KB-GOV-01 | Policy ownership and review | CC5.3
This policy has a named control owner and is reviewed at least annually, with the review frequency, version and approval recorded. Supporting procedures translate each requirement into repeatable steps.

## KB-GOV-02 | Deficiency tracking | CC4.2
Every control deficiency is recorded in issue tracking with a severity, an owner, a due date and a root cause. A remediation plan is agreed and closure is validated by someone independent of the fix.

## KB-COM-01 | Internal communication and escalation | CC2.2
Policy changes are distributed to affected staff through documented internal communication, and staff acknowledge material updates. An escalation path is defined for control failures and raised awareness is supported by periodic briefings.
