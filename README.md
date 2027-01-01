# Orange Belgium home internet usage for Home Assistant

> [!NOTE]
> **This is a personal project.** I made it for my own home, and it is only public because Home Assistant needs that to install it. You are welcome to look around, use it or make your own copy, but please don't expect maintenance or support. I won't be handling issues or accepting pull requests. Thank you for understanding!

A Home Assistant integration that shows the data usage of your Orange Belgium home internet. It uses the exact number from your Orange account.

It is not made or supported by Orange. It uses the same data services as the Orange customer zone, so it can stop working when Orange changes its website.

> **Early version:** it works with one real account (Livebox Up). The automatic tests run against a simulated Orange website.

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

### Update now

The **Update now** button reads the usage from Orange right away, without waiting for the next planned login. Orange updates the number at its own moments, so the value can stay the same. **Last updated by Orange** shows how old it is.

The button uses the current login while that still works, else it logs in again. It can log in 4 times in 24 hours, on top of the automatic logins. If an update is not possible, Home Assistant shows the reason.

### Time between updates

With **Time between updates** you choose how many hours the integration waits before it logs in to Orange again: 2 to 24, and 6 to start with. A shorter time means more logins, so 2 hours is the minimum. That is 12 automatic logins per day. A change works from the next hourly check, without a restart.

### Peak limit

Orange does not send a limit. The integration uses 3 TB (3000 GB) for peak hours and no limit for off-peak hours. You can change the limit in Home Assistant with the **Peak limit** entity, also from a dashboard or automation. The other sensors follow at once.

| Entity | Example on day 15 of 30 at 23:30, with 1600 GB used in peak hours |
| --- | --- |
| Peak limit (you can change it) | 3000 GB |
| Peak limit used | 53.3% |
| Peak data left | 1400 GB |
| Period progress | 50% |
| Days left in period | 15, not counting today |
| Peak allowance so far | 1500 GB. Each day adds 100 GB, in equal steps for every hour from 17:00 to midnight. |
| Peak difference from allowance | 100 GB. A negative number means you used less than the allowance. |
| Peak pace | "Ahead of schedule" when you used more than the allowance, else "Within schedule" |

**Peak time now** is on from 17:00 until midnight, Belgian time, every day.

The period progress counts today as a full day, and the allowance counts the current peak hour as a full hour. The usage can be up to 6 hours old, so the difference and the pace use the allowance at the moment Orange last updated the usage.

## Install

### With the Marketplace

This needs Home Assistant 2026.11 or newer. It only works while this repository is public.

1. Go to **Settings > Marketplace** and choose **Add from link**.
2. Enter `https://github.com/NikolaInvernizzi/ha-orange-usage` and choose **Add**. If Home Assistant is not connected to GitHub yet, connect it first: **Settings > Devices & services > Marketplace**, three-dots menu, **Reconfigure**.
3. Open **Orange Belgium Home Internet** in the Marketplace and choose **Install**.
4. Restart if Home Assistant asks for it.

On Home Assistant 2026.3 to 2026.10, add the same link as a custom repository in HACS, with type **Integration**.

### By hand

Copy the folder `custom_components/orange_home_internet` to `custom_components` in your Home Assistant configuration folder and restart. This works from Home Assistant 2026.3, also with a private repository.

### Add your account

Go to **Settings > Devices & services > Add integration** and search for **Orange Belgium Home Internet**.

## Dashboard card

The folder [dashboards](dashboards) has a ready-made card that needs no extra downloads. On your dashboard, choose **Add card > Manual** and paste one of these files:

- [card-en.yaml](dashboards/card-en.yaml) if Home Assistant was in English when you added the integration
- [card-nl.yaml](dashboards/card-nl.yaml) if it was in Dutch

If the card says that an entity was not found, choose that entity again in the card editor.

## Your login

- Your username and password are stored by Home Assistant, not in this repository. They are sent only to Orange.
- In a test, an Orange login no longer worked after about an hour. To avoid logging in all day, the integration logs in by itself once every 6 hours, so 4 times in 24 hours. You can change that with **Time between updates**, and the maximum follows. The **Update now** button has 4 logins of its own. It reads the usage every hour while a login still works. In between, the sensors keep their last values.
- If an update fails, for example because Orange refuses the login or cannot be reached, the sensors also keep their last values. The reason is in the log, and **Last updated by Orange** shows how old the values are.
- After a restart, the sensors start with the last values from before it. A restart does not use a login, unless the next planned one is due.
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

## License

[MIT](LICENSE)
