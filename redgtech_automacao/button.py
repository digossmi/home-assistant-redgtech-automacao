import logging
import asyncio

from homeassistant.components.button import ButtonEntity, ButtonDeviceClass
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.entity import EntityCategory
from homeassistant.components import persistent_notification

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinators = hass.data[DOMAIN][entry.entry_id]["coordinators"]

    buttons = []
    for coordinator in coordinators:
        if "2" in coordinator.board_name.lower():
            buttons.append(RedgtechSonoffButton(coordinator, hass))

    async_add_entities(buttons)


class RedgtechSonoffButton(CoordinatorEntity, ButtonEntity):

    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, hass: HomeAssistant):
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._hass = hass
        self._attr_unique_id = f"{DOMAIN}_{coordinator.board_name}_sonoff_restart"
        # Troque pelo switch do Sonoff (ou tomada) que alimenta a sua placa
        self._sonoff_entity = "switch.sonoff_da_placa"

    @property
    def name(self):
        return f"Reiniciar {self._coordinator.board_name} (Sonoff)"

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._coordinator.board_name)},
            "name": self._coordinator.board_name,
            "manufacturer": "Redgtech",
            "model": f"Placa {self._coordinator.num_channels} Canais",
        }

    async def async_press(self) -> None:
        _LOGGER.info(f"🔘 Botão Sonoff pressionado para reiniciar {self._coordinator.board_name}")

        persistent_notification.async_create(
            self._hass,
            f"🔄 Reiniciando {self._coordinator.board_name} via Sonoff...\n\n"
            f"Desligando alimentação por 3 segundos.",
            title=f"Reiniciando {self._coordinator.board_name}",
            notification_id=f"{DOMAIN}_sonoff_restart_{self._coordinator.board_name}"
        )

        try:
            await self._hass.services.async_call(
                "switch",
                "turn_off",
                {"entity_id": self._sonoff_entity},
                blocking=True
            )
            _LOGGER.info(f"⚡ Sonoff desligado - aguardando 3 segundos")

            await asyncio.sleep(3)

            await self._hass.services.async_call(
                "switch",
                "turn_on",
                {"entity_id": self._sonoff_entity},
                blocking=True
            )
            _LOGGER.info(f"⚡ Sonoff religado - placa reiniciando")

            persistent_notification.async_create(
                self._hass,
                f"✅ Power cycle concluído!\n\n"
                f"A placa {self._coordinator.board_name} foi reiniciada.\n"
                f"Aguarde alguns segundos para voltar ao normal.",
                title=f"Restart Concluído - {self._coordinator.board_name}",
                notification_id=f"{DOMAIN}_sonoff_restart_{self._coordinator.board_name}"
            )

            async def remove_notification():
                await asyncio.sleep(15)
                persistent_notification.async_dismiss(
                    self._hass,
                    f"{DOMAIN}_sonoff_restart_{self._coordinator.board_name}"
                )

            self._hass.async_create_task(remove_notification())

        except Exception as err:
            _LOGGER.error(f"❌ Erro ao acionar Sonoff: {err}")

            persistent_notification.async_create(
                self._hass,
                f"❌ Falha ao reiniciar via Sonoff!\n\n"
                f"Erro: {err}\n"
                f"Verifique se o Sonoff {self._sonoff_entity} está disponível.",
                title=f"Erro no Restart - {self._coordinator.board_name}",
                notification_id=f"{DOMAIN}_sonoff_restart_{self._coordinator.board_name}"
            )
