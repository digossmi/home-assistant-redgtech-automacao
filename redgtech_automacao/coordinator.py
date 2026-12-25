from datetime import timedelta
import aiohttp
import asyncio
import logging
import time

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.core import HomeAssistant

from .const import DOMAIN, CONF_BOARD_IP, CONF_BOARD_IP_SECONDARY, CONF_BOARD_NAME, CONF_NUM_CHANNELS

_LOGGER = logging.getLogger(__name__)

# Reinicio automatico pelo IP secundario quando o principal para de responder
FALHAS_PARA_REINICIAR = 2
ESPERA_ENTRE_REINICIOS = 600  # segundos


class RedgtechCoordinator(DataUpdateCoordinator):

    def __init__(self, hass: HomeAssistant, board_config: dict):
        self.board_config = board_config
        self.board_ip = board_config[CONF_BOARD_IP]
        self.board_ip_secondary = board_config.get(CONF_BOARD_IP_SECONDARY, "")
        self.board_name = board_config[CONF_BOARD_NAME]
        self.num_channels = board_config.get(CONF_NUM_CHANNELS, 16)
        self._session = None
        self._request_lock = asyncio.Lock()
        self._falhas_principal = 0
        self._ultimo_reinicio = None
        self._reiniciou_nesta_queda = False
        self._current_ip = self.board_ip

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{self.board_name}",
            update_interval=timedelta(seconds=60),
        )



    async def _get_session(self):
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=8)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session

    async def _try_ip(self, ip: str, timeout_seconds: int = 8) -> dict:
        try:
            session = await self._get_session()
            _LOGGER.debug(f"Tentando conectar em {ip} ({self.board_name})")

            timeout = aiohttp.ClientTimeout(total=timeout_seconds)
            async with session.get(f"http://{ip}/L", timeout=timeout) as response:
                if response.status != 200:
                    raise UpdateFailed(f"HTTP {response.status}")

                data = await response.json(content_type=None)
                _LOGGER.debug(f"✅ Sucesso ao conectar em {ip} ({self.board_name})")
                return data

        except asyncio.TimeoutError:
            raise UpdateFailed(f"Timeout ao conectar em {ip}")
        except aiohttp.ClientError as err:
            raise UpdateFailed(f"Erro de conexão: {err}")
        except Exception as err:
            raise UpdateFailed(f"Erro inesperado: {err}")



    async def _reiniciar_pelo_secundario(self):
        if self._reiniciou_nesta_queda:
            return
        agora = time.monotonic()
        if self._ultimo_reinicio is not None and agora - self._ultimo_reinicio < ESPERA_ENTRE_REINICIOS:
            return
        self._ultimo_reinicio = agora
        self._reiniciou_nesta_queda = True
        _LOGGER.warning(
            f"Reiniciando {self.board_name} pelo IP secundário {self.board_ip_secondary}: "
            f"IP principal falhou {self._falhas_principal} vezes"
        )
        try:
            session = await self._get_session()
            timeout = aiohttp.ClientTimeout(total=8)
            async with session.get(f"http://{self.board_ip_secondary}/L?restart", timeout=timeout) as response:
                if response.status != 200:
                    _LOGGER.error(f"Reinício de {self.board_name} recusado: HTTP {response.status}")
        except Exception as err:
            _LOGGER.error(f"Erro ao reiniciar {self.board_name}: {err!r}")

    async def _async_update_data(self):
        async with self._request_lock:
            try:
                data = await self._try_ip(self.board_ip)

                if self._current_ip != self.board_ip:
                    _LOGGER.info(
                        f"✅ {self.board_name} voltou para IP primário {self.board_ip}"
                    )
                self._current_ip = self.board_ip
                self._falhas_principal = 0
                self._reiniciou_nesta_queda = False
                return data

            except Exception as primary_err:
                self._falhas_principal += 1
                _LOGGER.warning(
                    f"⚠️ Falha no IP primário {self.board_ip}: {primary_err}"
                )

                if self.board_ip_secondary:
                    try:
                        data = await self._try_ip(self.board_ip_secondary, timeout_seconds=12)

                        if self._current_ip != self.board_ip_secondary:
                            _LOGGER.warning(
                                f"⚠️ {self.board_name} mudou para IP secundário (WiFi) {self.board_ip_secondary}"
                            )

                        self._current_ip = self.board_ip_secondary
                        if self._falhas_principal >= FALHAS_PARA_REINICIAR:
                            await self._reiniciar_pelo_secundario()
                        return data

                    except Exception as secondary_err:
                        _LOGGER.error(
                            f"❌ Falha em ambos IPs para {self.board_name}: "
                            f"Primário: {primary_err}, Secundário: {secondary_err}"
                        )
                        raise UpdateFailed(
                            f"Placa inacessível em {self.board_ip} e {self.board_ip_secondary}"
                        )
                else:
                    _LOGGER.error(
                        f"❌ IP primário {self.board_ip} inacessível e sem IP secundário configurado"
                    )
                    raise UpdateFailed(f"Erro ao conectar em {self.board_ip}: {primary_err}")

    async def send_command(self, switch_id: int, state: str) -> bool:
        async with self._request_lock:
            command_url = f"http://{self._current_ip}/L?{switch_id}{state}"
            try:
                session = await self._get_session()
                timeout = aiohttp.ClientTimeout(total=5)
                async with session.get(command_url, timeout=timeout) as response:
                    success = response.status == 200
                    if success:
                        _LOGGER.info(
                            f"✅ Comando enviado via {self._current_ip}: "
                            f"Canal {switch_id} -> {state} ({self.board_name})"
                        )
                    else:
                        _LOGGER.warning(
                            f"⚠️ Falha no comando via {self._current_ip}: "
                            f"Status {response.status}"
                        )
                    return success
            except Exception as err:
                _LOGGER.error(f"❌ Erro ao enviar comando via {self._current_ip}: {err}")
                return False

    async def async_shutdown(self):
        if self._session and not self._session.closed:
            await self._session.close()
