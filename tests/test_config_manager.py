"""Tests para el sistema de configuración centralizada."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from src.config.config_manager import ConfigManager


class TestConfigManager(unittest.TestCase):
    """Tests para ConfigManager."""

    def test_wss_settings_reach_the_server_configuration(self) -> None:
        """La fachada no puede perder los campos nuevos al convertir el modelo."""
        with patch.dict(
            os.environ,
            {
                "PYAO_SERVER__WSS_PORT": "7668",
                "PYAO_SERVER__WSS_ORIGINS": '["https://example.invalid"]',
            },
        ):
            config = ConfigManager()
        section = config.get_section("server")
        assert section["wss_port"] == 7668
        assert section["wss_origins"] == ["https://example.invalid"]

    def setUp(self) -> None:
        """Configura entorno de prueba."""
        # Crear directorio temporal
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.temp_dir = Path(temporary.name)
        self.config_file = self.temp_dir / "test_server.toml"
        self.enterContext(patch.object(ConfigManager, "_instance", None))
        self.enterContext(patch.object(ConfigManager, "_config", {}))
        self.enterContext(
            patch(
                "src.config.config_manager.default_config_file",
                side_effect=lambda: self.config_file,
            )
        )
        self.enterContext(
            patch.dict(os.environ, PYAO_SERVER__PORT="9999", PYAO_LOGGING__LEVEL="DEBUG")
        )

    def test_default_config_creation(self) -> None:
        """Test que se crea configuración por defecto cuando no existe archivo."""
        config = ConfigManager()

        # Verificar valores por defecto
        assert config.get("server.port") == 9999  # Variable de entorno activa
        assert config.get("server.host") == "0.0.0.0"
        assert config.get("game.combat.melee_range") == 1
        assert config.get("game.work.exp_wood") == 10
        assert config.get("game.work.exp_per_level") == 100

        # Verificar que NO se creó el archivo (es read-only)
        assert not self.config_file.exists()

    def test_load_config_from_file(self) -> None:
        """Test que carga configuración desde archivo TOML existente."""
        os.environ.pop("PYAO_SERVER__PORT")
        os.environ.pop("PYAO_LOGGING__LEVEL")
        self.config_file = Path(__file__).parent.parent / "config" / "server.toml"
        assert self.config_file.is_file()
        config = ConfigManager()
        assert config.get("server.host") == "0.0.0.0"
        assert config.get("server.port") == 7666
        assert config.get("game.combat.melee_range") == 1
        assert config.get("game.work.exp_wood") == 10
        assert config.get("game.work.exp_per_level") == 100

    def test_environment_overrides(self) -> None:
        """Test que las variables de entorno funcionan cuando NO hay archivo TOML."""
        # Usar un archivo TOML que NO existe para que las env vars tengan efecto

        # Crear instancia (sin TOML, las env vars funcionan)
        config = ConfigManager()

        # Verificar que las variables de entorno se aplican cuando no hay TOML
        assert config.get("server.port") == 9999  # Desde env
        assert config.get("logging.level") == "DEBUG"  # Desde env

    def test_get_with_default(self) -> None:
        """Test método get con valor por defecto."""
        config = ConfigManager()

        # Valor existente
        assert config.get("server.port") == 9999  # Variable de entorno activa

        # Valor no existente con default
        assert config.get("nonexistent.key", "default_value") == "default_value"
        assert config.get("missing.number", 42) == 42

        # Valor no existente sin default
        assert config.get("nonexistent.key") is None

    def test_set_and_reload(self) -> None:
        """Test métodos set y reload."""
        config = ConfigManager()

        # Verificar valor inicial (desde env vars, no hay TOML)
        assert config.get("server.port") == 9999  # Variable de entorno activa

        # Modificar valor
        config.set("server.port", 8888)
        assert config.get("server.port") == 8888

        # Crear nuevo valor
        config.set("new.section.value", "test")
        assert config.get("new.section.value") == "test"

        # Recargar y verificar que vuelve a las variables de entorno
        config.reload()
        assert config.get("server.port") == 9999  # Variable de entorno (no hay TOML)
        # Los nuevos valores se pierden porque _save_config es no-op
        assert config.get("new.section.value") is None

    def test_get_section(self) -> None:
        """Test método get_section."""
        config = ConfigManager()

        server_section = config.get_section("server")
        assert isinstance(server_section, dict)
        assert "host" in server_section
        assert "port" in server_section

        # Sección inexistente
        empty_section = config.get_section("nonexistent")
        assert empty_section == {}

    def test_get_all(self) -> None:
        """Test método get_all."""
        config = ConfigManager()

        all_config = config.get_all()
        assert isinstance(all_config, dict)
        assert "server" in all_config
        assert "game" in all_config
        assert "logging" in all_config
        assert "redis" in all_config

        # Verificar que es una copia
        all_config["test"] = "value"
        assert config.get("test") is None

    def test_singleton_pattern(self) -> None:
        """Test que ConfigManager implementa singleton correctamente."""
        config1 = ConfigManager()
        config2 = ConfigManager()

        # Deben ser la misma instancia
        assert config1 is config2

        # Modificar en uno debe afectar al otro
        config1.set("test.value", "from_config1")
        assert config2.get("test.value") == "from_config1"

    def test_validation_errors(self) -> None:
        """Test validación de configuración con errores."""
        for key in list(os.environ):
            if key.startswith("PYAO_"):
                del os.environ[key]
        self.config_file.write_text("""
[server]
port = 100  # Puerto inválido (< 1024)

[game.combat]
base_critical_chance = 1.5  # Probabilidad inválida (> 1.0)
melee_range = -1  # Rango inválido (< 0)
""")

        with pytest.raises(ValueError, match="Error validando configuración"):
            ConfigManager()
        assert not getattr(ConfigManager._instance, "_initialized", False)
