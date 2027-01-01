"""Use trusted platform keyrings or session-only secrets."""

import sys


class Vault:
    def __init__(self, namespace, keyring_backend=None):
        self.service = "ZoteroResearchAgent:" + namespace
        self.session = {}
        self.last_error = None
        if keyring_backend is None:
            try:
                import keyring

                # Do not accept chain, file or plaintext fallback backends.
                if sys.platform == "linux":
                    from contextlib import closing

                    import secretstorage
                    from keyring.backends.SecretService import Keyring

                    # An initial settings read must not open a modal "create
                    # keyring" prompt on a fresh desktop or a headless session.
                    # Use an existing, unlocked default collection only.
                    if Keyring.viable:
                        with closing(secretstorage.dbus_init()) as bus:
                            collection = secretstorage.get_collection_by_alias(
                                bus, "default"
                            )
                            if not collection.is_locked():
                                keyring_backend = Keyring()
                                # SecretService reads this optional attribute dynamically.
                                setattr(
                                    keyring_backend,
                                    "preferred_collection",
                                    collection.collection_path,
                                )
                else:
                    keyring_backend = keyring.get_keyring()
                    trusted = (
                        "keyring.backends.macOS"
                        if sys.platform == "darwin"
                        else "keyring.backends.Windows"
                    )
                    if type(keyring_backend).__module__ != trusted:
                        keyring_backend = None
            except Exception:
                keyring_backend = None
        self.backend = keyring_backend

    def get(self, key):
        self.last_error = None
        if key in self.session:
            return self.session[key]
        try:
            return (
                self.backend.get_password(self.service, key) if self.backend else None
            )
        except Exception:
            self.last_error = "系统钥匙串或凭据存储拒绝读取；请解锁并允许访问，或重新输入密钥并选择“仅本次使用”。"
            return None

    def put(self, key, secret, session_only=False):
        if session_only:
            self.session[key] = secret
            return "session"
        if not self.backend:
            raise ValueError("系统凭据存储不可用；如需临时保存，请选择“仅本次使用”。")
        try:
            self.backend.set_password(self.service, key, secret)
        except Exception:
            raise ValueError(
                "系统凭据保存失败；如需临时保存，请选择“仅本次使用”。"
            ) from None
        self.session.pop(key, None)
        return "system"

    def clear(self, key):
        self.session.pop(key, None)
        if self.backend:
            try:
                self.backend.delete_password(self.service, key)
            except Exception:
                if self.get(key) or self.last_error:
                    raise ValueError("系统凭据清除失败") from None
