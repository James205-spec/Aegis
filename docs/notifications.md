# Notifications – and Ægis as an app on the iPhone

When Ægis needs you, you get a system notification: on the iPhone lock screen, as a banner on the Mac, on Android and on
Windows. Tapping it opens exactly the place in Ægis it is about.

![Notifications in the profile](screenshots/90-notifications.png)

## When does Ægis notify you?

| Occasion | Notification |
|---|---|
| Ægis needs a decision, an approval or an answer | “Ægis needs you” (when truly urgent “Ægis: urgent”, which stays until you tap it) |
| Someone assigns you a task, comments on it or completes it | “Max assigned you a task: …” |
| A reminder is due | “⏰ Reminder: …” |
| A scheduled job finished or failed | “Daily briefing is done.” |
| A long answer is ready while you were in another app | “Ægis has answered” |

“Ægis needs you” is sent by the agent itself through the **notify user** tool (`notify_user`) – mostly from scheduled jobs
that run without you. To keep it in check there are at most six per hour. Every notification also appears in the bell in
Ægis and – if linked – in Telegram.

## Setting up iPhone and iPad

Ægis goes on the iPhone as a **Home Screen app** (web app, iOS 16.4 or later). It is free, needs no Apple Developer account
and no App Store, and updates arrive automatically with the server.

1. Open **Tailscale** on the iPhone and connect (as on the Pi).
2. In **Safari** open the Pi’s address, e.g. `https://raspberrypi.tail1234.ts.net`, and sign in.
3. Tap **Share** → **Add to Home Screen** → **Add**. The address is now saved – from now on Ægis starts from the Home Screen
   in full screen, without the browser bar.
4. Open Ægis **from the Home Screen**. Ægis asks whether it should notify you when it needs you → **Turn on**
   → iOS asks for permission → **Allow**.
5. To test: *Profile → Notifications → Send test notification*.

| | |
|---|---|
| ![Ægis offers notifications](screenshots/91-phone-offer-notifications.png) | ![Notifications turned on on the iPhone](screenshots/92-phone-notifications.png) |

**Important:**

- **HTTPS with a valid certificate.** Easiest with the Tailscale variant of the installer (`sudo ./deploy/install.sh
  --tailscale`) and the `….ts.net` name. The bare Tailscale IP `100.x.y.z` has no matching certificate. In your own network
  without Tailscale it works too if the iPhone trusts the Pi’s certificate (see
  [Raspberry Pi](raspberry-pi.md#trusting-the-certificate-home-network-variant)).
- **Safari itself (without the Home Screen) gets no notifications** – that is Apple’s rule. Ægis says so under
  *Profile → Notifications* and shows the steps.
- Turning off: *Profile → Notifications → Switch off on this device* or in iOS under *Settings → Notifications → Ægis*.

### Why no app from the App Store?

A native iPhone app would need the paid Apple Developer Program (99 € a year), a Mac with Xcode and, for notifications, an
Apple push key on the server. Self-installed apps without a paid account run only seven days and cannot receive push
notifications. The Home Screen app can do the same – full screen, icon, badge on the icon, sharing from other apps,
notifications – without all that.

## Android, Mac, Windows, Linux

- **Android** (Chrome, Edge, Samsung Internet): install Ægis or open it in the browser, *Profile → Notifications → Switch on on this device*.
- **Mac app:** notifications appear in Notification Center while the app is running – see
  [Mac app](mac-app.md#notifications). In a browser on the Mac (Safari, Chrome) it works as on Android.
- **Windows and Linux:** Chrome, Edge or Firefox, as on Android.

*Profile → Notifications* lists every device with notifications turned on; individual devices can be removed there.

## Security and privacy

- **End-to-end encrypted** according to RFC 8291 (aes128gcm): the device’s push service (Apple, Google, Mozilla, Microsoft)
  only transports ciphertext. Only the browser on the device knows the key.
- **VAPID** (RFC 8292): Ægis identifies itself with its own key pair. The private key is created at first use and stored
  AES-256-GCM encrypted in the database.
- **Only known push services.** Ægis only sends to the push servers of Apple, Google, Mozilla and Microsoft – an injected
  address cannot make the server contact other machines.
- **Lock screen:** under *Settings → General → Notifications* the administrator can turn off “Show text in the notification”. Then it
  only says “There is something new for you”, and the content appears only in Ægis.
- Unsubscribed devices (app deleted, permission withdrawn) are removed automatically.

## Tested – and what is still open

- Encryption checked against the reference library `http_ece`, VAPID signature, device management, delivery,
  unsubscribing and the agent tool in `tests/test_push.py`.
- In the browser test (`node e2e/run.mjs`): turning on, test notification, device list, turning off, the offer in the
  iPhone Home Screen app – against a simulated push service.
- **Not yet tested:** delivery through the real push servers of Apple and Google on a real iPhone (needs a device and a
  publicly reachable HTTPS address) and Mac notifications on a real Mac.
