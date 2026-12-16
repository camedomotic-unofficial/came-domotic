---
title: CAME Domotic
description: Instructions on how to integrate CAME Domotic devices with Home Assistant.
ha_category:
  - Cover
  - Climate
  - Light
  - Scene
  - Select
  - Sensor
  - Switch
  - Camera
  - Binary sensor
  - Image
ha_release: "2025.3"
ha_iot_class: Local Push
ha_codeowners:
  - "@camedomotic-unofficial"
ha_domain: came_domotic
ha_platforms:
  - binary_sensor
  - camera
  - climate
  - cover
  - image
  - light
  - scene
  - select
  - sensor
  - switch
ha_integration_type: hub
ha_config_flow: true
ha_dhcp: true
ha_quality_scale: bronze
---

The **CAME Domotic** {% term integration %} allows you to control and monitor your [CAME](https://www.came.com/) Domotic home automation system from Home Assistant. CAME is an Italian manufacturer known for gate automation, access control, and smart home systems.

This integration communicates locally with your CAME ETI/Domo server over your home network using the [aiocamedomotic](https://github.com/camedomotic-unofficial/aiocamedomotic) library. No cloud connection is required.

## Supported devices

The integration works with CAME Domotic servers (ETI/Domo system). The following device types are supported:

- **Lights** - On/off switches, dimmers, and RGB lights
- **Covers** - Shutters, awnings, venetian blinds, and gates, with tilt (slat) control where supported
- **Climate** - Thermoregulation zones with heating/cooling and fan speed control
- **Scenes** - Predefined and user-recorded scenarios that can be activated, with actions to record, rename, and delete custom scenarios
- **Switches** - Relays (on/off control), timers (enable/disable with scheduling), and per-load shedding participation
- **Binary sensors** - Digital inputs, load shedding (detached) state, and server connectivity status
- **Sensors** - Temperature, humidity, pressure sensors, energy meters, load shedding controllers, and scenario status
- **Cameras** - TVCC/IP cameras with RTSP streaming and JPEG snapshots
- **Images** - Floor plan map pages from the CAME server
- **Select** - Plant-level thermoregulation season (Winter/Summer/Off)

{% note %}
Which device types are available depends on the features configured on your specific CAME server. The integration automatically discovers and creates {% term entities %} only for the features your server reports.
{% endnote %}

## Prerequisites

Before setting up the integration, make sure you have:

- A CAME Domotic ETI/Domo server connected to your local network
- Network access from your Home Assistant instance to the CAME server (factory-default IP addresses are `192.168.1.3` and `192.168.0.3`)
- Valid credentials for the CAME server (factory defaults are username `admin` and password `admin`)

{% important %}
It is strongly recommended to change the default credentials on your CAME server before setting up this integration.
{% endimportant %}

{% include integrations/config_flow.md %}

The integration supports three ways to discover your CAME server:

1. **Automatic discovery**: When you start the setup flow, the integration probes known factory-default IP addresses and your local subnet for a CAME server. If found, it skips the host field and asks only for credentials.
2. **DHCP discovery**: If a CAME device (identified by its MAC address prefix `00:1C:B2`) joins your network, Home Assistant will notify you automatically.
3. **Manual setup**: Enter the server's IP address and credentials yourself.

### Configuration parameters

{% configuration_basic %}
Host:
description: "The IP address of your CAME Domotic server."
Username:
description: "The username for authenticating with the CAME server."
Password:
description: "The password for authenticating with the CAME server."
{% endconfiguration_basic %}

## Supported functionality

### Lights

The integration exposes CAME lights as Home Assistant light {% term entities %}. Three light types are supported:

| Light type | Color mode | Features                                     |
| ---------- | ---------- | -------------------------------------------- |
| Step/Step  | On/Off     | Turn on, turn off                            |
| Dimmer     | Brightness | Turn on, turn off, set brightness (0-100%)   |
| RGB        | RGB        | Turn on, turn off, set brightness, set color |

State changes use optimistic updates for a responsive UI: the entity state updates immediately after sending a command, then syncs with the server's confirmed state when the next long-poll update arrives.

### Covers

CAME openings are exposed as cover entities with the matching device class:

| CAME opening type | Device class | Tilt (slat) control |
| ----------------- | ------------ | ------------------- |
| Shutter           | Shutter      | Yes                 |
| Awning            | Awning       | No                  |
| Venetian blind    | Blind        | Yes                 |
| Gate              | Gate         | No                  |

Supported operations:

- **Open** / **Close** / **Stop** - Motor control (all types)
- **Open tilt** / **Close tilt** / **Stop tilt** - Slat control (shutters and venetian blinds only)

{% note %}
Position tracking is not available. The CAME server only reports motor direction (opening, closing, stopped), not a numerical position.
{% endnote %}

### Climate

Thermoregulation zones are exposed as climate entities. The CAME system uses a two-axis model:

- **Season** (plant-level): Winter or Summer, controlled via the **Thermo season** select entity
- **Mode** (zone-level): Off, Manual, Auto, or Jolly

The season determines whether the zone operates in heating or cooling mode:

| Season | Manual mode | Auto mode | Off |
| ------ | ----------- | --------- | --- |
| Winter | Heat        | Auto      | Off |
| Summer | Cool        | Auto      | Off |

Additional climate features:

- **Target temperature**: 5.0-34.0 &deg;C in 0.1 &deg;C steps
- **Fan mode**: Off, Low, Medium, High, Auto (only for fan-coil zones)
- **Preset**: Jolly mode (a special CAME scheduling preset)

{% tip %}
When you manually adjust the target temperature, the zone automatically switches to Manual mode. This is because the CAME server ignores temperature changes in Auto or Jolly modes.
{% endtip %}

### Scenes

CAME scenarios are exposed as scene entities. Activating a scene triggers the corresponding scenario on the CAME server. A companion sensor entity reports each scenario's status (Off, Triggered, Active) and tracks when it was last triggered. A `user_defined` state attribute distinguishes custom (user-recorded) scenarios from the predefined ones.

You can also record new custom scenarios and rename or delete existing ones directly from Home Assistant using the scenario management actions (see [Actions](#actions) below).

### Switches

Three types of switches are available:

- **Relays**: Simple on/off control for generic relay actuators
- **Timers**: Enable/disable control for scheduled timers, with extra state attributes showing the configured schedule (active days and time slots)
- **Load shedding**: A configuration switch per managed load, controlling whether the load _participates in load shedding_ (the same toggle offered by the official CAME app)

Timer switches also support the **set_timer_timetable** entity service for configuring schedules from automations (see [Actions](#actions) below).

{% important %}
The load shedding switch does **not** turn the appliance on or off. It only tells the load shedding controller whether it may detach (shed) that load when consumption exceeds the overload threshold. Turning it off excludes the load from shedding regardless of priority.
{% endimportant %}

### Binary sensors

- **Digital inputs**: Read-only sensors that report Active or Idle state, with a `last_triggered` timestamp attribute
- **Load detached**: A problem sensor per managed load that turns on when the load shedding controller has detached (shed) the load due to an overload — useful for notifications and automations (for example, "⚠️ Oven was shed due to overload"). The load's shedding `priority` (lower values are detached first) and the raw relay output `status` are available as attributes
- **Server connectivity**: A diagnostic sensor that shows whether the CAME server is reachable

### Sensors

| Sensor type                    | Device class                       | Unit           | Description                                                                                              |
| ------------------------------ | ---------------------------------- | -------------- | -------------------------------------------------------------------------------------------------------- |
| Zone temperature               | Temperature                        | &deg;C         | Current temperature from thermoregulation zones                                                          |
| Analog sensor                  | Temperature, Humidity, or Pressure | &deg;C, %, hPa | Standalone analog sensors                                                                                |
| Analog input                   | Temperature, Humidity, or Pressure | &deg;C, %, hPa | Analog input probes                                                                                      |
| Energy meter power             | Power                              | W              | Instantaneous power measured by an energy meter (updated in real time)                                   |
| Energy last 24h / last month   | -                                  | Wh             | Rolling average energy values reported by the server (diagnostic)                                        |
| Load shedding controller power | Power                              | W              | Current power measured by a load shedding controller (attributes: `max_power`, `hysteresis`, `meter_id`) |
| Scenario status                | -                                  | -              | Reports Off, Triggered, or Active                                                                        |
| Ping latency                   | Duration                           | ms             | Round-trip time to the CAME server (diagnostic, disabled by default)                                     |

Analog sensors and inputs are classified by the type and unit the server reports. Analog inputs whose unit is a variant of `C` (such as `°C` or `c`) are treated as temperatures too. Analog sensors of an unrecognized type with unit `C` are shown as temperatures in &deg;C. Any other unrecognized type or unit is shown as a generic sensor with the unit reported by the server.

#### Unavailable and implausible readings

While a zone thermostat or an analog probe is unpowered or unreachable (for example, during a mains power outage), the CAME server keeps answering but marks its reading as unavailable. This applies to temperature, humidity, pressure and generic analog readings alike. The affected sensors then show **unknown** instead of a value, so no bogus reading (such as 6116.6 &deg;C) reaches history, long-term statistics or automations. The same applies when the server leaves a reading out entirely.

As a further safety net, values outside a physically plausible range are also shown as **unknown**:

- **Temperature** (zone temperature, analog sensors and analog inputs): -50 to 100 &deg;C.
- **Humidity** (analog sensors and analog inputs): 0 to 100 %.
- **Pressure** (analog sensors and analog inputs): 300 to 1100 hPa.

The climate entity stays available, but its current and target temperature show as unknown under the same rules. The same ranges apply to its `antifreeze`, `t1`, `t2` and `t3` temperature attributes and to its `dehumidifier_setpoint` humidity attribute, which are set to `null` when out of range. While the target temperature is unavailable or out of range, changing the zone's mode, preset or fan speed fails with an error, because the CAME server needs the current target temperature to apply those changes (and the integration does not resend an implausible one). Setting a new target temperature still works: it switches the zone to Manual mode with the value you choose.

Changing the fan speed also fails with an error while the zone reports a mode that the integration doesn't recognize, because the change resends the zone's current mode. Set an HVAC mode first.

Sensors show the reading again as soon as the server reports a valid value.

#### Energy meters

Each CAME energy meter appears as its own device with a power sensor showing the instantaneous power on the measured line. The CAME server pushes a new reading whenever the measured power changes, so the sensor updates in real time. The raw `meter_type` and `produced` fields reported by the server are available as state attributes.

Two additional diagnostic sensors expose the rolling average energy values (`last 24h` and `last month`) exactly as reported by the server. The stored energy history of all meters can be cleared with the `came_domotic.reset_energy_counters` action (see [Actions](#actions) below).

{% note %}
**Using energy meters with the Home Assistant Energy dashboard**: the Energy dashboard requires a _cumulative_ energy sensor, but CAME servers only report instantaneous power and rolling averages — the integration does not fabricate a counter. To feed the Energy dashboard, create a [Riemann sum integral helper](https://www.home-assistant.io/integrations/integration/) on top of the meter's power sensor (**Settings** > **Devices & services** > **Helpers** > **Create helper** > **Integral sensor**, method _left_), which produces the cumulative kWh sensor the dashboard expects.
{% endnote %}

### Cameras

IP cameras connected to the CAME Domotic system are exposed as camera entities. Features depend on the camera configuration:

- **RTSP streaming**: Live video stream via the HA stream component (for cameras with RTSP URIs)
- **JPEG snapshots**: Still image capture from cameras with a snapshot URI

{% note %}
Flash-based (SWF) cameras are not supported for streaming.
{% endnote %}

### Images

Floor plan map pages configured on the CAME server are displayed as image entities. These show the background images (floor plans) from the server's map configuration.

### Select

A **Thermo season** select entity is created when thermoregulation zones are present. It controls the plant-level season setting that applies to all zones:

- **Winter** - Zones operate in heating mode
- **Summer** - Zones operate in cooling mode
- **Plant off** - All thermoregulation is disabled

## Area and floor mapping

On first setup, the integration reads the plant topology (floors and rooms) from the CAME server and automatically creates matching floors and areas in Home Assistant. Device entities are assigned to the corresponding area based on their room configuration on the CAME server.

## Device information

Each CAME server appears as a device in Home Assistant with the following information:

- **Manufacturer**: CAME
- **Model**: Server type and board information as reported by the server
- **Serial number**: Server serial number (when available)
- **Software version**: Server firmware version
- **Hardware version**: Server board identifier

Individual device entities (lights, covers, climate zones, etc.) appear as child devices linked to the server.

## Data updates

The integration uses a **push-based** update mechanism:

1. On startup, a full data fetch retrieves all device states from the server.
2. A background **long-polling** task continuously listens for incremental state changes. The server holds each request open for up to 25 seconds and answers as soon as something changes, so the affected entities update immediately. If nothing changes in that window, the integration simply asks again: a quiet plant is normal and does not produce warnings or availability changes.
3. A separate **ping coordinator** monitors server connectivity every 60 seconds (every 10 seconds when disconnected).

This means state changes made through the CAME system (physical buttons, other clients) are reflected in Home Assistant within seconds, without waiting for a polling interval.

The server reports the **current state** of each changed device, not every intermediate step: if a device changes several times in quick succession, only its latest state may be delivered. For example, a scenario can go from Off straight to Active without a Triggered state ever being reported; the scenario status sensor still records this as a trigger in its `last_triggered` attribute. This does not apply to a full data refresh (after a connection problem, a plant configuration change or the `came_domotic.force_refresh` action): the refresh cannot tell when the scenario was activated, so `last_triggered` is left unchanged.

If a long-poll request fails (for example, the server does not answer in time), some updates may have been lost. The integration logs a warning (repeated failures are logged only at debug level, until listening succeeds again), waits a few seconds, performs a full data refresh to resynchronize all entities, and then resumes listening for changes. If that refresh fails too, the integration keeps listening for changes and retries the refresh every 30 seconds until it succeeds.

If the server becomes unreachable, all entities are marked as unavailable. When connectivity is restored, a full data refresh is performed and the long-poll loop resumes automatically.

## Actions

The integration provides the following service actions:

### Action `came_domotic.force_refresh`

Force a full data refresh from the CAME server. Useful after making configuration changes directly on the server, or when entity states (for example, energy meter readings) appear stuck or out of sync.

| Data attribute    | Required | Description                         |
| ----------------- | -------- | ----------------------------------- |
| `config_entry_id` | Yes      | The CAME Domotic server to refresh. |

### Action `came_domotic.create_user`

Create a new user on the CAME Domotic server.

| Data attribute    | Required | Description                                                                                                       |
| ----------------- | -------- | ----------------------------------------------------------------------------------------------------------------- |
| `config_entry_id` | Yes      | The CAME Domotic server.                                                                                          |
| `username`        | Yes      | Username for the new user.                                                                                        |
| `password`        | Yes      | Password for the new user.                                                                                        |
| `group`           | No       | Terminal group name. Defaults to `*` (all groups). Use the `get_terminal_groups` action to list available groups. |

### Action `came_domotic.delete_user`

Delete a user from the CAME Domotic server.

| Data attribute    | Required | Description                     |
| ----------------- | -------- | ------------------------------- |
| `config_entry_id` | Yes      | The CAME Domotic server.        |
| `username`        | Yes      | Username of the user to delete. |

{% note %}
You cannot delete the user that the integration is currently authenticated with.
{% endnote %}

### Action `came_domotic.change_password`

Change a user's password on the CAME Domotic server. If you change the password of the currently authenticated user, the integration's stored credentials are updated automatically.

| Data attribute     | Required | Description                        |
| ------------------ | -------- | ---------------------------------- |
| `config_entry_id`  | Yes      | The CAME Domotic server.           |
| `username`         | Yes      | Username whose password to change. |
| `current_password` | Yes      | The user's current password.       |
| `new_password`     | Yes      | The desired new password.          |

### Action `came_domotic.get_users`

List all users configured on the CAME Domotic server. This action returns a response with the list of usernames.

| Data attribute    | Required | Description                       |
| ----------------- | -------- | --------------------------------- |
| `config_entry_id` | Yes      | The CAME Domotic server to query. |

### Action `came_domotic.get_terminal_groups`

List available terminal groups on the CAME Domotic server. Call this before creating a user to discover valid group names.

| Data attribute    | Required | Description                       |
| ----------------- | -------- | --------------------------------- |
| `config_entry_id` | Yes      | The CAME Domotic server to query. |

### Action `came_domotic.start_scenario_recording`

Start recording a new custom scenario on the CAME Domotic server. All device actions performed after this call (whether from Home Assistant, the CAME app, or physical controls) are captured into the scenario until you stop the recording.

| Data attribute    | Required | Description                           |
| ----------------- | -------- | ------------------------------------- |
| `config_entry_id` | Yes      | The CAME Domotic server to record on. |
| `name`            | Yes      | Name of the new scenario.             |

### Action `came_domotic.stop_scenario_recording`

Stop the ongoing scenario recording and save the new scenario. The action returns the newly created scenario (ID and name), when identifiable. The integration reloads automatically so the new scenario appears as a scene entity right away.

| Data attribute    | Required | Description                                         |
| ----------------- | -------- | --------------------------------------------------- |
| `config_entry_id` | Yes      | The CAME Domotic server where recording is ongoing. |

#### Example: Record a "Good night" scenario

```yaml
# 1. Start recording
action: came_domotic.start_scenario_recording
data:
  config_entry_id: YOUR_CONFIG_ENTRY_ID
  name: "Good night"

# 2. Perform the actions to capture, e.g.:
action: light.turn_off
target:
  area_id: living_room

action: cover.close_cover
target:
  entity_id: cover.living_room_shutter

# 3. Stop recording and save the scenario
action: came_domotic.stop_scenario_recording
data:
  config_entry_id: YOUR_CONFIG_ENTRY_ID
```

### Action `came_domotic.rename_scenario`

Rename a user-defined scenario on the CAME Domotic server. The integration reloads automatically so the scene entity reflects the new name.

| Data attribute    | Required | Description                   |
| ----------------- | -------- | ----------------------------- |
| `config_entry_id` | Yes      | The CAME Domotic server.      |
| `name`            | Yes      | Current name of the scenario. |
| `new_name`        | Yes      | New name for the scenario.    |

### Action `came_domotic.delete_scenario`

Permanently delete a user-defined scenario from the CAME Domotic server. The corresponding scene entity is removed automatically.

| Data attribute    | Required | Description                     |
| ----------------- | -------- | ------------------------------- |
| `config_entry_id` | Yes      | The CAME Domotic server.        |
| `name`            | Yes      | Name of the scenario to delete. |

{% important %}
Deleting a scenario is irreversible.
{% endimportant %}

{% note %}
Only user-defined (custom) scenarios can be renamed or deleted — predefined system scenarios are read-only. If multiple user-defined scenarios share the same name, the most recently created one is targeted.
{% endnote %}

### Action `came_domotic.reset_energy_counters`

Reset the stored energy consumption history of all energy meters on the CAME Domotic server. Instantaneous power readings are not affected.

| Data attribute    | Required | Description                                      |
| ----------------- | -------- | ------------------------------------------------ |
| `config_entry_id` | Yes      | The CAME Domotic server whose counters to reset. |

{% important %}
This action is irreversible and affects **all** energy meters on the server.
{% endimportant %}

### Action `came_domotic.get_server_datetime`

Get the current date, time, timezone, and daylight saving status of the CAME Domotic server. This action returns a response with the following fields:

| Response field         | Description                                        |
| ---------------------- | -------------------------------------------------- |
| `datetime`             | The server's local date and time, as reported.     |
| `epoch`                | The server time as a Unix epoch timestamp.         |
| `utc_datetime`         | The server time in UTC (ISO 8601), when available. |
| `timezone`             | The server's configured timezone name.             |
| `daylight_saving_time` | Whether daylight saving time is active.            |

| Data attribute    | Required | Description                       |
| ----------------- | -------- | --------------------------------- |
| `config_entry_id` | Yes      | The CAME Domotic server to query. |

### Action `came_domotic.set_timer_timetable`

Configure the schedule for a CAME Domotic timer switch, including active days and time slots. This is an entity service targeting timer switch entities.

| Data attribute | Required | Description                                                                                                                                        |
| -------------- | -------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| `days`         | No       | List of day names the timer should be active (e.g., `["monday", "wednesday", "friday"]`). Days not listed will be disabled.                        |
| `slots`        | No       | List of up to 4 time slot objects with `start` and optional `stop` times in `HH:MM` or `HH:MM:SS` format. Slots beyond those provided are cleared. |

#### Example: Set a timer schedule

```yaml
action: came_domotic.set_timer_timetable
target:
  entity_id: switch.my_timer
data:
  days:
    - monday
    - tuesday
    - wednesday
    - thursday
    - friday
  slots:
    - start: "08:00"
      stop: "12:00"
    - start: "14:00"
      stop: "18:00"
```

## Automation examples

One of the greatest advantages of integrating your CAME Domotic system with Home Assistant is the ability to combine it with every other device and service in your smart home. Your CAME lights, covers, climate zones, and scenarios are no longer isolated — they can react to presence detection, weather forecasts, time of day, and any other {% term trigger %} that Home Assistant supports. The following examples show how a few lines of YAML can unlock powerful cross-system automations that would be impossible within the CAME ecosystem alone.

{% tip %}
The entity IDs used in these examples are illustrative. Replace them with the actual entity IDs from your installation, which you can find in {% my entities title="**Settings** > **Devices & services** > **Entities**" %}.
{% endtip %}

### Night routine: scenario triggers light shutdown

When the "Close all covers" scenario becomes active (e.g., triggered from a CAME wall button or schedule), automatically turn off all terrace lights.

```yaml
automation:
  - alias: "Turn off terrace lights on night scenario"
    trigger:
      - platform: state
        entity_id: sensor.close_all_covers_status
        to: "Active"
    action:
      - action: light.turn_off
        target:
          area_id: terrace
```

### Leaving home: full shutdown

When everyone leaves the house, turn off all lights, close all covers, and switch off the thermoregulation plant to save energy. This combines Home Assistant's person tracking with CAME lights, covers, and climate controls.

```yaml
automation:
  - alias: "Shut down house when everyone leaves"
    trigger:
      - platform: state
        entity_id: zone.home
        to: "0"
    action:
      - action: light.turn_off
        target:
          entity_id: all
      - action: cover.close_cover
        target:
          entity_id: all
      - action: select.select_option
        target:
          entity_id: select.thermo_season
        data:
          option: "Plant off"
```

### Movie mode: wall buttons trigger ambiance

When two digital input buttons in the living room are both pressed (both report Active), dim the ambient light to 30% and turn on the TV via a media player entity. This turns CAME wall buttons into a multi-press smart trigger.

```yaml
automation:
  - alias: "Movie mode when both buttons pressed"
    trigger:
      - platform: state
        entity_id: binary_sensor.living_room_button_left
        to: "on"
      - platform: state
        entity_id: binary_sensor.living_room_button_right
        to: "on"
    condition:
      - condition: state
        entity_id: binary_sensor.living_room_button_left
        state: "on"
      - condition: state
        entity_id: binary_sensor.living_room_button_right
        state: "on"
    action:
      - action: light.turn_on
        target:
          entity_id: light.living_room_ambient
        data:
          brightness: 77
      - action: media_player.turn_on
        target:
          entity_id: media_player.living_room_tv
```

### Timer override: disable irrigation on rain

When your weather integration reports rain, automatically disable the garden irrigation timer on the CAME server. When the weather clears, re-enable it. This prevents overwatering and saves water without manual intervention.

```yaml
automation:
  - alias: "Disable irrigation when raining"
    trigger:
      - platform: state
        entity_id: weather.home
    condition:
      - condition: template
        value_template: >
          {{ "rainy" in state_attr('weather.home', 'forecast')[0]['condition'] }}
    action:
      - action: switch.turn_off
        target:
          entity_id: switch.garden_irrigation_timer

  - alias: "Re-enable irrigation when weather clears"
    trigger:
      - platform: state
        entity_id: weather.home
    condition:
      - condition: template
        value_template: >
          {{ "rainy" not in state_attr('weather.home', 'forecast')[0]['condition'] }}
    action:
      - action: switch.turn_on
        target:
          entity_id: switch.garden_irrigation_timer
```

### Sunrise: natural light and energy saving

At sunrise, automatically open the living room and bathroom covers to let natural light in and turn off the garden lights. This simple automation replaces manual morning routines and reduces energy waste.

```yaml
automation:
  - alias: "Open covers and turn off garden lights at sunrise"
    trigger:
      - platform: sun
        event: sunrise
    action:
      - action: cover.open_cover
        target:
          entity_id:
            - cover.living_room_shutter
            - cover.bathroom_shutter
      - action: light.turn_off
        target:
          entity_id: light.garden_lights
```

## Known limitations

- **Cover position**: The CAME API does not report cover position as a percentage. Only the motor direction (opening, closing, stopped) is available.
- **Camera support**: The TVCC camera feature is not advertised in the server's feature list and is fetched best-effort. Flash (SWF) cameras are not supported for streaming.
- **Unreachable thermostats and implausible readings**: Readings reported as unavailable, and temperature, humidity or pressure values outside a plausible range, show as unknown. While a zone's target temperature is unavailable or out of range, you can't change its mode, preset or fan speed, only set a new temperature (see [Unavailable and implausible readings](#unavailable-and-implausible-readings)).
- **Thermoregulation temperature in Auto/Jolly mode**: The CAME server silently ignores temperature changes when a zone is in Auto or Jolly mode. The integration switches to Manual mode when you set a temperature to ensure the change takes effect.

## Troubleshooting

### Cannot connect to the CAME server

- Verify that the CAME server is powered on and connected to your network.
- Check that the IP address is correct. The factory default is `192.168.1.3` or `192.168.0.3`.
- Ensure there are no firewall rules blocking communication between Home Assistant and the CAME server.
- Try accessing the server's web interface directly in a browser at `http://<server-ip>/index.html` to confirm it is reachable.

### Authentication failed

- Double-check the username and password.
- If you recently changed the password on the CAME server, use the **Reconfigure** option in {% my integrations title="**Settings** > **Devices & services**" %} to update the stored credentials.
- The integration will automatically prompt for re-authentication if credentials become invalid.

### Entities show as unavailable

- The integration marks all entities as unavailable when the CAME server cannot be reached.
- Check network connectivity and server status. Try accessing the server's web interface directly in a browser at `http://<server-ip>/index.html` to confirm it is up and running.
- The ping coordinator checks every 60 seconds (10 seconds when disconnected). Entities will become available again automatically when connectivity is restored.

### Devices or entities are missing

- Only device types that your CAME server reports as available will be discovered. Check your server's configuration to ensure the expected features are enabled.
- Use the **Force refresh** action (`came_domotic.force_refresh`) to trigger a full re-scan of all devices.
- If you added devices to the CAME system after the integration was set up, the long-poll mechanism will detect plant configuration changes and refresh automatically.

### State changes are not reflected

- State changes from the CAME server are delivered via long-polling and typically appear within less than 1 second, but could take a bit more.
- Occasional `Long-poll failed ... resynchronizing` warnings in the log are harmless: the integration performs a full data refresh automatically. Frequent ones usually point to network or server issues.
- If updates seem stuck (for example, energy meter readings that stop changing), use the **Force refresh** action (`came_domotic.force_refresh`) to perform a full data sync without restarting the integration.
- If a force refresh does not help, reload the integration: go to {% my integrations title="**Settings** > **Devices & services**" %}, open the CAME Domotic integration and select **Reload** from its three-dot menu. From an automation or script, you can do the same with the `homeassistant.reload_config_entry` action, targeting any entity or device of the integration.

### Enabling debug logs

To help diagnose issues, you can enable debug logging for the integration. Add the following to your `configuration.yaml`:

```yaml
logger:
  default: info
  logs:
    custom_components.came_domotic: debug
    aiocamedomotic: debug
    aiocamedomotic.traffic: debug
```

- `custom_components.came_domotic` enables debug logs for the integration itself (coordinator activity, entity setup, service calls).
- `aiocamedomotic` enables debug logs for the underlying library (API calls, connection lifecycle).
- `aiocamedomotic.traffic` can be used instead of (or in addition to) `aiocamedomotic` to log the raw HTTP requests and responses exchanged with the CAME server, which is useful for diagnosing protocol-level issues.

{% tip %}
All log output is automatically anonymized by the library. Sensitive information such as passwords, usernames, keycodes, and MAC addresses is never included in log messages. You can safely share debug logs when reporting issues.
{% endtip %}

### Reporting issues

If you are experiencing issues that are not covered above, please [open an issue](https://github.com/camedomotic-unofficial/came-domotic/issues) on the project's GitHub repository. Include relevant debug log entries and a description of your setup to help with troubleshooting.

## Removing the integration

This integration follows standard integration removal. No extra steps are required.

{% include integrations/remove_device_service.md %}
