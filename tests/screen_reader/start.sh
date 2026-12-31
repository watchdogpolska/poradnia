#!/bin/bash
# Starts a screen, Orca and Firefox, and then runs the given command.
export DISPLAY=:${DISPLAY_NUMBER:-1} SPEECH_LOG=/tmp/speech.log
export XDG_RUNTIME_DIR=/tmp/runtime GNOME_ACCESSIBILITY=1 REMOTE_PORT=$((9300 + ${DISPLAY_NUMBER:-1}))
mkdir -p -m 700 "$XDG_RUNTIME_DIR"
: >"$SPEECH_LOG"

wait_for() { # SECONDS COMMAND...
  local seconds=$1
  shift
  for _ in $(seq $((seconds * 5))); do
    "$@" >/dev/null 2>&1 && return
    sleep 0.2
  done
  echo "Not ready after $seconds s: $*"
  cat /tmp/*.out
  exit 1
}

Xvfb "$DISPLAY" -screen 0 "${SCREEN_SIZE:-1280x900}x24" >/tmp/xvfb.out 2>&1 &
wait_for 15 xdotool getdisplaygeometry
openbox >/tmp/openbox.out 2>&1 &
gsettings set org.gnome.desktop.interface toolkit-accessibility true 2>/dev/null
/usr/libexec/at-spi-bus-launcher --launch-immediately >/tmp/at-spi.out 2>&1 &
sleep 1
orca >/tmp/orca.out 2>&1 &
# Orca says that it is on.
wait_for 30 test -s "$SPEECH_LOG"

mkdir -p /tmp/profile
cat >/tmp/profile/user.js <<'P'
user_pref("accessibility.force_disabled", -1);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("intl.accept_languages", "pl");
user_pref("intl.locale.requested", "pl");
user_pref("signon.rememberSignons", false);
P
firefox-esr --profile /tmp/profile --remote-debugging-port "$REMOTE_PORT" about:blank >/tmp/firefox.out 2>&1 &
wait_for 40 grep -q "WebDriver BiDi listening" /tmp/firefox.out
wait_for 20 xdotool search --onlyvisible --class firefox

"$@"
