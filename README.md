# Orange Belgium home internet usage for Home Assistant

A Home Assistant integration that shows the data usage of your Orange Belgium home internet. It uses the exact number from your Orange account.

It is not made or supported by Orange. It uses the same data services as the Orange customer zone, so it can stop working when Orange changes its website.

> **First version:** the tests run against a simulated Orange website. It has not logged in to the real one from Home Assistant yet.

## Sensors

| Sensor | Notes |
| --- | --- |
| Data used, peak and off-peak | In GB, starts again each period |
| Period start and end | |
| Last updated by Orange | When Orange last changed the number |
| Monthly price | Including surcharges, as on the "Mijn producten" page |
| Plan, modem | |
| Maximum download and upload speed, region, connection type | Orange sends only a plan code. The values come from a list per plan and are not measurements. |
| Customer number, Easy Switch ID, FCL ID | Off by default, because they identify your account |

There is no sensor for a limit or percentage. Orange sent no limit for the unlimited plan this was made with.

## Install

You need Home Assistant 2026.3 or newer.

**With HACS** (only works while this repository is public):

1. In HACS, open the menu at the top right and choose **Custom repositories**.
2. Add `https://github.com/NikolaInvernizzi/ha-orange-usage` with type **Integration**.
3. Download **Orange Belgium Home Internet** and restart Home Assistant.

**By hand:** copy the folder `custom_components/orange_home_internet` to `custom_components` in your Home Assistant configuration folder and restart.

Then go to **Settings > Devices & services > Add integration** and search for **Orange Belgium Home Internet**.

## Your login

- Your username and password are stored by Home Assistant, not in this repository. They are sent only to Orange.
- In a test, an Orange login no longer worked after about an hour. To avoid logging in all day, the integration logs in once every 6 hours, and at most 4 times in 24 hours. It reads the usage every hour while a login still works. In between, the sensors keep their last values.
- The login is not kept when Home Assistant restarts, so each restart uses one of the 4 logins.
- If Orange refuses the password, automatic logins stop until you enter a new one.
- Orange uses bot protection. If it refuses Home Assistant, the integration waits 12 hours before it tries again. It does not try to get around the protection.

## If something goes wrong

Every login, expiry and refusal is in the Home Assistant log with the reason. For more detail, add this to `configuration.yaml` and restart:

```yaml
logger:
  logs:
    custom_components.orange_home_internet: debug
```

The log and the downloadable diagnostics leave out your login, cookies, tokens and customer numbers. Never share a browser recording (`.har` file), because it can contain your password.

## Development

```bash
pip install -r requirements-test.txt
pytest
```

This needs Python 3.14.

## Credits

[myTselection/orange](https://github.com/myTselection/orange), an integration for Orange Belgium mobile subscriptions, showed how the login form works.
