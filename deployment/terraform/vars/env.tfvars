staging_project_id      = "rickbot-adk-dev"
staging_app_domain_name = ["staging.rickbot.co.uk", "rickbot-staging.just2good.co.uk"]

prod_project_id        = "rickbot-adk-prd"
cicd_runner_project_id = "rickbot-adk-prd"
prod_app_domain_name   = ["rickbot.co.uk", "rickbot.just2good.co.uk", "www.rickbot.co.uk"]

region                 = "europe-west4"
cb_region              = "europe-west1" # Avoid quota restrictions with deployment region

artifact_repo_name         = "rickbot-adk-gar"
service_name               = "rickbot-adk"
app_name                   = "rickbot_react"
agent_name                 = "rickbot_agent"
model                      = "gemini-4-hydrogen"
google_genai_use_vertexai  = true
portfolio_project_id       = "dazbo-portfolio"

staging_min_instances      = 0
staging_max_instances      = 1
prod_min_instances         = 0
prod_max_instances         = 1

rate_limit                 = "60"
auth_required              = "True"
google_cloud_location      = "global"

my_org                     = "gcp-demos.just2good.co.uk"
repository_name            = "rickbot-adk"
repository_owner           = "derailed-dash"
repository_desc            = "Rickbot ADK - a multi-personality chatbot built using Google ADK and Gemini, and leveraging Agent-Starter-Pack and Gemini CLI"
host_connection_name       = "git-rickbot-adk" # Name of the host connection to create in Cloud Build.
create_cb_connection       = true
create_repository          = true
github_app_installation_id = "57835445" # Installation ID of the Google Cloud Build GitHub App on your repo.
github_pat_secret_id       = "git-rickbot-adk-github-oauthtoken-16d9ed" # ID of the Secret Manager secret containing GitHub Personal Access Token (PAT) for repository connection.

GOOGLE_CLIENT_ID_STAGING = "147304899500-vcr92142ugd0d4a972ug0ekstvsiq4ad.apps.googleusercontent.com"
GOOGLE_CLIENT_ID_PROD    = "1094194231039-r7sahldfg6ekqpsvgnk0jl874p80o7pn.apps.googleusercontent.com"

GITHUB_CLIENT_ID_STAGING = "Ov23liUAcX13ozSa0T0N"
GITHUB_CLIENT_ID_PROD    = "Ov23liMCYpE3jKxUuILm"   