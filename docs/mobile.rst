Mobile interface
================

The mobile interface is served under ``/mobile/``.

Styles and scripts
------------------

Edit mobile styles in ``poradnia/assets/scss/mobile/`` and scripts in
``poradnia/assets/js/mobile/``. Run ``make gulp`` to build plain and minified
files in ``poradnia/static/mobile/``.

Shared parts
------------

The footer (``_footer_content.html``) and the donation messages
(``_donate_message.html``, ``_donate_alternative_message.html``) are shared with
the desktop version. Change them there, not in ``templates/mobile/``. Both
versions also use the same cookies to remember a closed donation popup.

Unsent forms are kept as drafts by ``poradnia/assets/js/form_drafts.js``, also
shared. A draft stays in the current browser tab and is removed when the form is
sent or the user logs out. Do not store form content in ``localStorage``.

The feedback widget is deliberately left out of the mobile version. It needs the
desktop scripts and styles, which mobile pages do not load, and its floating
button would cover content on narrow screens.

Smoke test
----------

1. In a private browser window, enable a 390 px-wide mobile viewport.
   Open ``/mobile/`` and choose **Zgłoś sprawę**.
2. Submit a synthetic question with a unique ``example.com`` address and a
   small image. Check the on-screen confirmation and the activation email in
   Maildump.
3. Open the mobile activation link and set a password. Verify you land in
   **Moje sprawy** and can see the case title, status, and attachment.
4. Open the case, choose **Odpowiedz**, send a reply, and reload the case.
   Confirm that the reply appears in the conversation.
5. In a private window, use ``/mobile/logowanie/`` and **Nie pamiętasz hasła?**.
   Open the reset link in Maildump, set a password, and sign in again.
6. Repeat at 320 px and with the built-in WCAG mode. Check keyboard focus,
   form errors, and that long case subjects fit without horizontal scrolling.
