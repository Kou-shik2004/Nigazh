# AWS free plan: the limits that break something

Production runs on an AWS free-plan account (design 3.25): $100 of credits at sign-up and $20 for each of five
activities, so $200 at most. Nothing is paid beyond the credits. The one thing paid outside AWS is the domain.

## Shutdown date

**1 June 2027** at the latest (read from the account on 1 Dec 2026, `aws freetier get-account-plan-state`): the free
plan ends then, or when the credits are used up, whichever comes first. The five activities were done on 1 Dec: $200 of credits. Before it ends:

1. Save what the portfolio keeps: the recorded demo and screenshots.
2. Remove the infrastructure (`infra/README.md`, Shut down).
3. Remove the domain's records and the outside services' production keys (Clerk, Razorpay, Brevo, Turnstile, Grafana
   Cloud, Sentry).

After the end AWS closes the account itself, keeps its content 90 days and then deletes it. Upgrading to the paid plan
within those 90 days brings it back ([AWS, Choosing a plan](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html),
read 1 Dec 2026).

## Region

Sydney (`ap-southeast-2`). The account was made with AWS's "new experience", which fixes an India account to Sydney.
Services in use that live elsewhere: CloudFront's certificate is asked for in US East (`us-east-1`). Whether this
account type allows that is checked at the first `tofu apply`.

## Limits

| Limit | What it breaks here | What we do | Source and date |
|---|---|---|---|
| Joining AWS Organizations, setting up Control Tower and a few other actions turn the account into a paid plan on their own | Usage past the credits would be billed to the card | Never create an Organization or turn on advanced features. The CLI signs in with `aws login` | [AWS, Choosing a plan](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html), 1 Dec 2026 |
| The plan ends after 6 months or when the credits run out, and the account closes | The site goes down | Budget alerts; the date above | The same page |
| Some services and features are not on the free plan | A resource may be refused when it is created | Check the error, never upgrade to get past it without Koushik | The same page |
| A cost budget counts credits as a payment | Spend reads as 0, so no alert ever fires | The budget excludes the "Credit" charge type, over one custom 6-month period | Checked 1 Dec 2026 |
| RDS: automated backups are limited. Creating a database with 7 days fails with `FreeTierRestrictionError: The specified backup retention period exceeds the maximum available to free tier customers` | The database cannot be created as first designed | Backups are kept 1 day, with point-in-time restore inside it (C7, changed 1 Dec) | Three users' reports from 2026, one fixed it with 1 day; AWS's [retention page](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_WorkingWithAutomatedBackups.BackupRetention.html) does not name the limit. Seen on our own account on 1 Dec 2026: 7 days refused, 1 day accepted |
| RDS on the free plan: `db.t3.micro` and `db.t4g.micro` only, and a limit on the number of instances | A restore drill makes a second instance; it may be refused | Delete the drill's database at once. If refused, delete nothing else without a final snapshot | [AWS, RDS free](https://aws.amazon.com/rds/free/); the instance limit is from one user's report (`InstanceQuotaExceeded`), 1 Dec 2026 |

AWS also emails by itself when 50%, 25% and 10% of the credits remain, and 15, 7 and 2 days before the six months end
([AWS, Control your costs](https://docs.aws.amazon.com/hands-on/latest/control-your-costs-free-tier-budgets/control-your-costs-free-tier-budgets.html),
1 Dec 2026).
