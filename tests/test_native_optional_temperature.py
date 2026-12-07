"""Temperature is sent only when CHAT_TEMPERATURE is configured.

Reasoning models, including the landing zone default chat model
(gpt-5-nano), reject ``temperature`` with HTTP 400 "Unsupported parameter".
The landing zone does not publish CHAT_TEMPERATURE, so a hardcoded default
broke every native turn with the default deployment.
"""

from native.agent import create_agent
from test_native_runtime import RecordingClient, fake_config


async def turn_options(values):
    client = RecordingClient()
    await create_agent(fake_config(values, mode="conversational"), client=client).run("question")
    ((_, options),) = client.calls
    return options


async def test_temperature_is_omitted_when_not_configured():
    assert "temperature" not in await turn_options({})


async def test_empty_temperature_is_treated_as_unset():
    assert "temperature" not in await turn_options({"CHAT_TEMPERATURE": ""})


async def test_configured_temperature_is_sent():
    assert (await turn_options({"CHAT_TEMPERATURE": "0.7"}))["temperature"] == 0.7
