"""This module contains service initialisation functions for the Rickbot agent."""

from functools import cache

from google.adk.artifacts import GcsArtifactService, InMemoryArtifactService
from google.adk.sessions import BaseSessionService, InMemorySessionService
from google.cloud import firestore  # type: ignore[attr-defined]

from rickbot_utils.config import config
from rickbot_utils.logging_utils import setup_logger

logger = setup_logger(config.agent_name)


@cache
def get_artifact_service():
    """Initialise and return the artifact service. Use GcsArtifactService if artifact_bucket is set."""

    if config.artifact_bucket:
        logger.info(f"Using GcsArtifactService with artifact bucket: {config.artifact_bucket}")
        return GcsArtifactService(config.artifact_bucket)

    logger.info("Using InMemoryArtifactService")
    return InMemoryArtifactService()


@cache
def get_session_service() -> BaseSessionService:
    """Initialise and return the session service. The session services creates sessions."""
    # For now, we'll use the in-memory service.
    # This can be expanded later to support persistent services.
    return InMemorySessionService()


@cache
def _get_firestore_client() -> firestore.Client:
    """Initialise and return the Firestore client."""
    return firestore.Client(project=config.project_id)


def get_user_role(user_id: str, provider: str) -> str:
    """
    Retrieve the role for a given user from Firestore.
    Queries the 'users' collection for a document where both 'id' and 'provider' match.
    Defaults to 'standard' if the user is not found.
    """
    try:
        db = _get_firestore_client()
        # Query by the stable 'id' and 'provider' fields to prevent collisions
        logger.debug(f"Firestore Query: collection='users', where id == '{user_id}' AND provider == '{provider}'")
        from google.cloud.firestore_v1.base_query import FieldFilter
        docs = (
            db.collection("users")
            .where(filter=FieldFilter("id", "==", user_id))
            .where(filter=FieldFilter("provider", "==", provider))
            .limit(1)
            .get()
        )

        if docs:
            role = docs[0].to_dict().get("role", "standard")
            logger.debug(f"Retrieved role '{role}' for user_id '{user_id}' ({provider}) from doc '{docs[0].id}'")
            return role
        else:
            logger.debug(f"No Firestore document found for user_id '{user_id}' ({provider})")
    except Exception as e:
        logger.error(f"Error retrieving role for user_id '{user_id}': {e}")
        raise

    return "standard"


def get_required_role(persona_id: str) -> str:
    """
    Retrieve the required role for a given persona from Firestore.
    Defaults to 'standard' if the persona document does not exist.
    Fails closed (propagates exceptions) on Firestore errors so RBAC is never bypassed.
    """
    try:
        db = _get_firestore_client()
        doc_ref = db.collection("persona_tiers").document(persona_id.lower())
        doc = doc_ref.get()
        if doc.exists:
            required_role = doc.to_dict().get("required_role", "standard")
            logger.debug(f"Retrieved required role '{required_role}' for persona '{persona_id}'")
            return required_role
    except Exception as e:
        logger.error(f"Error retrieving required role for persona '{persona_id}': {e}")
        raise

    return "standard"


def sync_user_metadata(user_id: str, provider: str, email: str, name: str) -> None:
    """
    Ensures user metadata is up to date in Firestore.
    If the user doesn't exist (queried by 'id' and 'provider' fields), 
    creates a new document with ID format: {name}:{provider}:{id} for readability.
    """
    try:
        db = _get_firestore_client()
        from google.cloud.firestore_v1.base_query import FieldFilter
        docs = (
            db.collection("users")
            .where(filter=FieldFilter("id", "==", user_id))
            .where(filter=FieldFilter("provider", "==", provider))
            .limit(1)
            .get()
        )

        data = {
            "id": user_id,
            "provider": provider,
            "email": email,
            "name": name,
            "last_logged_in": firestore.SERVER_TIMESTAMP
        }

        if docs:
            # Update existing document
            doc_ref = docs[0].reference
            doc_ref.update(data)
            logger.debug(f"Updated metadata for user {user_id} ({provider})")
        else:
            # Create new document with readable ID
            # Clean name for ID use (alphanumeric only)
            safe_name = "".join(c for c in name if c.isalnum()) or f"user-{user_id[:8]}"
            doc_id = f"{safe_name}:{provider}:{user_id}"
            data["role"] = "standard"
            db.collection("users").document(doc_id).set(data)
    except Exception as e:
        logger.error(f"Error syncing metadata for user {user_id} ({provider}): {e}")
