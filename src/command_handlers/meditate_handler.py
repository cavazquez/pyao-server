"""Handler para comando de meditación."""

import logging
from typing import TYPE_CHECKING

from src.commands.base import Command, CommandHandler, CommandResult
from src.commands.meditate_command import MeditateCommand

if TYPE_CHECKING:
    from src.messaging.message_sender import MessageSender
    from src.repositories.player_repository import PlayerRepository

logger = logging.getLogger(__name__)


class MeditateCommandHandler(CommandHandler):
    """Handler para comando de meditación (solo lógica de negocio)."""

    def __init__(
        self,
        player_repo: PlayerRepository,
        message_sender: MessageSender,
    ) -> None:
        """Inicializa el handler.

        Args:
            player_repo: Repositorio de jugadores.
            message_sender: Enviador de mensajes.
        """
        self.player_repo = player_repo
        self.message_sender = message_sender

    async def handle(self, command: Command) -> CommandResult:
        """Ejecuta el comando de toggle de meditación (solo lógica de negocio).

        Args:
            command: Comando de meditación.

        Returns:
            Resultado de la ejecución.
        """
        if not isinstance(command, MeditateCommand):
            return CommandResult.error("Comando inválido: se esperaba MeditateCommand")

        user_id = command.user_id

        logger.info("MeditateCommandHandler: toggle de meditación para user_id %d", user_id)

        try:
            # Obtener estado actual de meditación
            is_currently_meditating = await self.player_repo.is_meditating(user_id)

            stats = await self.player_repo.get_stats(user_id)
            if not stats or int(stats.get("min_hp", 0)) <= 0:
                return CommandResult.error("No puedes meditar estando muerto.")
            # Toggle: cambiar estado
            new_state = not is_currently_meditating
            await self.player_repo.set_meditating(user_id, new_state)
            confirmed = await self.message_sender.sync_meditation(user_id, self.player_repo)
            if confirmed is None:
                return CommandResult.error("La sesión de este personaje ya no está activa.")
            if confirmed != new_state:
                # El tick ya publicó la cancelación. No anunciar una transición obsoleta.
                logger.debug("Cambió la meditación antes de confirmarla para user_id %d", user_id)
            elif confirmed:
                await self.message_sender.send_console_msg(
                    "Comienzas a meditar. Recuperas maná con cada intento exitoso de meditación."
                )
                logger.info("user_id %d comenzó a meditar", user_id)
            else:
                await self.message_sender.send_console_msg("Dejas de meditar.")
                logger.info("user_id %d dejó de meditar", user_id)

            return CommandResult.ok(
                data={
                    "user_id": user_id,
                    "is_meditating": confirmed,
                }
            )

        except Exception:
            logger.exception("Error al procesar toggle de meditación")
            return CommandResult.error("Error interno al procesar meditación")
