# First deployment from Windows PowerShell

Start at the repository root and keep the same terminal open. Steps 1 and 2 work without creating cloud resources. All later steps assume a reviewed account and cost approval. Start with development.

## 1. Prepare a local release

Install [Python 3.12](https://www.python.org/downloads/), [Git](https://git-scm.com/downloads), [Terraform](https://developer.hashicorp.com/terraform/install) 1.11 or later in the 1.x series and [Node.js](https://nodejs.org/en/download). Use a short local path if your Windows environment limits path lengths.

```powershell
git --version
terraform version
node --version
py -3.12 -m venv .venv
$python = (Resolve-Path .venv/Scripts/python.exe).Path
& $python -m pip install -r requirements-local.txt
& $python scripts/validate.py
```

Skip venv creation if you already used the quick start. Stop at a failed command. The validation script builds `.build/release.zip`, initializes providers with the backend disabled, then checks all three Terraform roots. It uses mock AWS plans and leaves no real infrastructure behind.

The ZIP contains the Linux CPython 3.12 dependencies, assets, schema, initializer and RDS trust bundle. The build caches dependencies by the requirements file digest. To refresh the CA bundle or redownload wheels, move the corresponding hash-named directory out of `.build` before rebuilding. Never edit the ZIP between plan and apply.

## 2. Identify the account and review permissions

Install [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) for the cloud steps. Obtain a short-lived deployment role through your administrator. For [IAM Identity Center](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html), run the following and name your profile `cloudscale-dev` when asked. If your organization provides another profile, select that name.

```powershell
aws --version
aws configure sso
$env:AWS_PROFILE = "cloudscale-dev"
$env:AWS_REGION = "us-east-1"
aws sso login --profile $env:AWS_PROFILE
aws sts get-caller-identity
```

Check that the account and role match the approved sandbox. Avoid root accounts and access keys in files. Ask the administrator for scoped rights to create and manage the resources in [the modules](../infra/modules/) and read the public AMI parameter. The role needs permission to pass only the CloudScale EC2 and Lambda roles to the appropriate services. The first deployment in an account may also need service-linked role creation. Budget management needs billing permissions. Optional DNS requires access to the chosen hosted zone. Use a separate account or deployment role for production.

Confirm two standard AZs, NAT/EIP quotas, RDS PostgreSQL 17 instance availability and the regional price. Check overlapping VPC ranges if connecting an existing network. Reserve a stable public egress address for your browser. Your laptop's private Wi-Fi address will not work as the public source CIDR.

**Cost gate.** Review [estimated costs](COSTS.md) with the account owner before continuing. Even the state bucket can incur storage and request fees.

## 3. Bootstrap remote state once per account and region

```powershell
terraform -chdir=infra/bootstrap init
terraform -chdir=infra/bootstrap plan "-var=region=$env:AWS_REGION"
terraform -chdir=infra/bootstrap apply "-var=region=$env:AWS_REGION"
```

Read the proposed changes and type `yes` only if approved. The bootstrap stores its own state locally. Securely back up `infra/bootstrap/terraform.tfstate` outside Git and restrict filesystem access. A team should transfer this small state to its existing secure administrative backend. Use an existing bootstrap state on subsequent machines. Do not duplicate the bucket.

The application backend needs bucket listing limited to the environment prefix, GetObject and PutObject on its state key, and GetObject, PutObject and DeleteObject on the matching `.tflock`. See [S3 backend access requirements](https://developer.hashicorp.com/terraform/language/backend/s3). Use different roles for the two keys. Never publish state, plans or the contents of `.terraform`.

## 4. Set the development inputs

```powershell
$bucket = terraform -chdir=infra/bootstrap output -raw bucket
$region = terraform -chdir=infra/bootstrap output -raw region
Copy-Item infra/dev/terraform.tfvars.example infra/dev/terraform.tfvars
notepad infra/dev/terraform.tfvars
```

Copy the example only on first setup. Save the account ID from STS as a quoted 12-digit string. Set `region` to the deployment region, `client_cidr` to your approved public IPv4 address followed by `/32`, and `alert_email` to a monitored address. Replace the example values. Choose the account budget with the owner. Leave the certificate and DNS fields commented for a brief HTTP-only dev test using synthetic data. Use HTTPS for anything confidential.

| Input | Effect |
| --- | --- |
| `min_instances` | 1 or 2 for dev, 2–5 for prod. Use 2 for a dev recovery drill |
| `ami_id` | Optional pinned AL2023 x86_64 image with AWS CLI v2, dnf and systemd. Otherwise the latest public SSM image is selected |
| `certificate_arn`, `domain` | Pair an issued regional ACM certificate with a matching lowercase hostname |
| `zone_id` | Optional existing public Route 53 hosted zone ID. Omit for manual DNS |
| `allow_teardown` | Production only. Leave false during normal operation |

## 5. Initialize, inspect and apply

```powershell
terraform -chdir=infra/dev init -reconfigure "-backend-config=bucket=$bucket" "-backend-config=region=$region"
terraform -chdir=infra/dev validate
terraform -chdir=infra/dev plan "-out=review.tfplan"
terraform -chdir=infra/dev show review.tfplan
```

The state key is `cloudscale/dev/terraform.tfstate`. Verify region, roles, CIDR, number of NAT gateways, private RDS and the expected fleet size. Stop if unrelated changes appear. A saved plan contains sensitive information. **Applying a saved plan starts provisioning immediately without another Terraform prompt.** Execute only the approved plan.

```powershell
terraform -chdir=infra/dev apply review.tfplan
terraform -chdir=infra/dev output -raw url
terraform -chdir=infra/dev output -json deployment
```

Terraform creates networking first. RDS and the schema function must succeed before compute is launched. Database creation and instance registration can take several minutes. If a deployment fails, check the [runbook](OPERATIONS.md). Partial deployments continue billing. Re-plan from the same state after fixing the cause.

## 6. Prove basic operation

Confirm the SNS email subscription from the AWS message. Open the URL from the allowlisted network. Run the browser health check and then the commands below.

```powershell
$url = terraform -chdir=infra/dev output -raw url
Invoke-RestMethod "$url/healthz"
Invoke-RestMethod "$url/readyz"
& $python tests/exercise.py smoke --env dev
```

Expect HTTP 200, status `ok` and database `PostgreSQL`. Check the EC2 target group for a healthy target and CloudWatch for `cloudscale-dev`. The readiness timer begins after startup. Metrics and emails can lag. Save [redacted evidence](../evidence/README.md) and follow [the test procedure](TESTING.md) only for approved additional exercises.

## 7. Promote or tear down

For a later approved production deployment, repeat steps 2–6 with the production profile, account, bootstrap outputs and `infra/prod` paths. Use `--env prod` for smoke only. The state key is `cloudscale/prod/terraform.tfstate`. Supply an issued certificate in the same AWS region and account as the ALB. For Route 53 use an existing delegated public zone with no conflicting record. For external DNS create a CNAME from a subdomain to the `alb_dns` output, then test the certificate hostname. Pin a tested AMI and promote the reviewed release digest. Confirm both targets and Multi-AZ RDS before routing users.

For a disposable lab, follow [cleanup](OPERATIONS.md#cleanup) the same day. Closing the terminal has no effect on charges.
