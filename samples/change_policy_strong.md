# Acme Payments Ltd: Change Management Policy (v2.1, approved)

## 1. Purpose and ownership
This policy defines how changes to production systems are requested, assessed, approved, tested, deployed and reviewed. The control owner is the Change Manager. The policy is reviewed annually and the review frequency, version and approval are recorded.

## 2. Change requests and authorization
Every authorized change starts as a change request that records the business reason, the systems affected and the requester. A change may be deployed only after change approval by the Change Advisory Board or a delegated approver who is not the implementer.

## 3. Risk assessment
Each change request includes a documented risk assessment with likelihood, impact and a risk rating. High risk changes require an impact assessment and sign off from the named risk owner.

## 4. Testing and rollback
Each change is tested in a non production environment and the testing results are attached to the ticket. Every change request includes a rollback plan with a trigger, steps and an owner.

## 5. Access and segregation of duties
Production access follows least privilege. Segregation of duties is enforced: the developer of a change cannot approve or deploy it alone. A quarterly access review covers all production access.

## 6. Logging and monitoring
All production changes are recorded in the change log and system activity is captured in the audit log. Monitoring and alerting rules detect unauthorized or failed changes and anomalies are escalated to security operations.

## 7. Incidents and emergency changes
A change that causes a major incident is handled under the incident response procedure, which covers containment, investigation and communication. An emergency change may be deployed to restore service with on call manager approval and is reviewed by the board within five working days.

## 8. Evidence
Change tickets, test results, approval and deployment records are retained for twelve months.
