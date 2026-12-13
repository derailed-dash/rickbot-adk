# Create Artifact Registry repository for Docker images

resource "google_artifact_registry_repository" "repo" {
  location      = var.region
  repository_id = var.artifact_repo_name
  description   = "Repo for application images"
  format        = "DOCKER"
  project       = var.cicd_runner_project_id

  cleanup_policies {
    id     = "delete-untagged-cache-layers"
    action = "DELETE"
    condition {
      tag_state  = "UNTAGGED"
      older_than = "604800s" # 7 days
    }
  }

  cleanup_policies {
    id     = "delete-old-tagged-versions"
    action = "DELETE"
    condition {
      tag_state  = "TAGGED"
      older_than = "2592000s" # 30 days
    }
  }

  cleanup_policies {
    id     = "keep-recent-tagged-versions"
    action = "KEEP"
    most_recent_versions {
      keep_count = 10
    }
  }

  depends_on = [resource.google_project_service.cicd_services, resource.google_project_service.deploy_project_services]
}
