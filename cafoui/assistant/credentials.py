"""Clé API de Kpanlingan, rangée dans la base d'authentification chiffrée de QGIS.

La clé n'est jamais écrite en clair : QGIS la chiffre avec un **mot de passe
principal** choisi par l'utilisateur (le même que celui de QGIS, si QGIS est
installé sur ce PC). Cafoui ne garde, dans ses réglages, que l'identifiant de
la configuration (ex. « a1b2c3d »), pas la clé.

Sans clé enregistrée, Kpanlingan essaie la variable d'environnement
ANTHROPIC_API_KEY, ou une connexion faite avec ``ant auth login``.
"""

from qgis.core import QgsApplication, QgsAuthMethodConfig, QgsSettings

from cafoui.core.i18n import tr

SETTINGS_KEY = "cafoui/assistant/authcfg"
CONFIG_NAME = "Cafoui — Kpanlingan"
# Méthode « Basic » de QGIS : on range la clé dans son champ mot de passe (chiffré).
AUTH_METHOD = "Basic"


class CredentialsError(Exception):
    """Erreur de rangement de la clé (message en français)."""


def _manager():
    manager = QgsApplication.authManager()
    if manager.isDisabled():
        raise CredentialsError(tr("La base d'authentification de QGIS est indisponible : {0}")
                               .format(manager.disabledMessage()))
    return manager


def saved_config_id() -> str:
    return QgsSettings().value(SETTINGS_KEY, "") or ""


def has_saved_key() -> bool:
    config_id = saved_config_id()
    if not config_id:
        return False
    try:
        return config_id in _manager().configIds()
    except CredentialsError:
        return False


def master_password_exists() -> bool:
    """Un mot de passe principal a-t-il déjà été choisi sur ce PC ?"""
    return _manager().masterPasswordHashInDatabase()


def is_unlocked() -> bool:
    """Le mot de passe principal a-t-il été saisi pendant cette session ?"""
    return _manager().masterPasswordIsSet()


def unlock(password: str) -> bool:
    """Saisit le mot de passe principal (le crée s'il n'existe pas encore)."""
    if not password:
        return False
    return _manager().setMasterPassword(password, True)


def save_api_key(key: str, master_password: str = "") -> None:
    """Chiffre et enregistre la clé (remplace la précédente)."""
    key = key.strip()
    if not key:
        raise CredentialsError(tr("Saisissez la clé API."))
    if not is_unlocked() and not unlock(master_password):
        raise CredentialsError(tr("Mot de passe principal incorrect."))
    manager = _manager()
    config = QgsAuthMethodConfig(AUTH_METHOD)
    old_id = saved_config_id()
    if old_id and old_id in manager.configIds():
        manager.loadAuthenticationConfig(old_id, config, True)
    config.setName(CONFIG_NAME)
    config.setMethod(AUTH_METHOD)
    config.setConfig("username", "anthropic")
    config.setConfig("password", key)
    if config.id():
        ok = manager.updateAuthenticationConfig(config)
    else:
        ok, config = manager.storeAuthenticationConfig(config)
    if not ok:
        raise CredentialsError(tr("La clé n'a pas pu être enregistrée."))
    QgsSettings().setValue(SETTINGS_KEY, config.id())


def load_api_key() -> str:
    """Clé enregistrée (``""`` s'il n'y en a pas). Le mot de passe principal doit être saisi."""
    if not has_saved_key():
        return ""
    if not is_unlocked():
        raise CredentialsError(tr("Saisissez le mot de passe principal pour utiliser la clé."))
    config = QgsAuthMethodConfig()
    ok, config = _manager().loadAuthenticationConfig(saved_config_id(), config, True)
    if not ok:
        raise CredentialsError(tr("La clé enregistrée n'a pas pu être lue."))
    return config.config("password", "")


def forget_api_key() -> None:
    config_id = saved_config_id()
    if config_id and config_id in _manager().configIds():
        _manager().removeAuthenticationConfig(config_id)
    QgsSettings().remove(SETTINGS_KEY)
