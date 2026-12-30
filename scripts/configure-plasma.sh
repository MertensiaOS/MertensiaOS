#!/usr/bin/env bash
# The live and setup accounts keep GDM's GNOME default until setup retires.
set -euo pipefail

build=/run/plasma-build
test -x /usr/bin/startplasma-wayland
test -x /usr/bin/kwin_wayland
test -x /usr/libexec/xdg-desktop-portal-kde
grep -Fxq DesktopNames=KDE /usr/share/wayland-sessions/plasma.desktop
grep -Fq daemon/FallbackSession /usr/share/gdm/gdm.schemas
test -f /usr/share/dbus-1/services/org.kde.LogoutPrompt.service

# Plasma's Users module manages traditional accounts. Expose the encrypted
# Accounts launcher in its place, including in application search.
rm /usr/lib64/qt6/plugins/plasma/kcms/systemsettings/kcm_users.so \
   /usr/share/applications/kcm_users.desktop
sed -i 's/^NoDisplay=true$/OnlyShowIn=KDE;/' /usr/share/applications/org.mertensia.Accounts.desktop
sed -i 's/^OnlyShowIn=GNOME;$/OnlyShowIn=GNOME;KDE;/' /etc/xdg/autostart/org.mertensia.BootHealth.desktop
grep -Fxq 'OnlyShowIn=GNOME;KDE;' /etc/xdg/autostart/org.mertensia.BootHealth.desktop

# Retain oo7 for Secret Service and the same Flatpak permission review policy.
# GDM hands off the login password, but only GNOME starts the daemon by
# default. Start it with Plasma too so the login keyring can be unlocked.
systemctl --global add-wants plasma-workspace.target oo7-daemon.service
install -Dm0644 "$build/plasma/kwalletrc" /etc/xdg/kwalletrc
portals=/usr/share/xdg-desktop-portal/kde-portals.conf
test -f /usr/share/xdg-desktop-portal/portals/oo7-portal.portal
sed -i 's/^org.freedesktop.impl.portal.Secret=.*/org.freedesktop.impl.portal.Secret=oo7-portal/' "$portals"
grep -Fxq 'org.freedesktop.impl.portal.Secret=oo7-portal' "$portals"

# Fedora's KDE profile supplies Firefox and Discover defaults ahead of
# /usr/share/applications. Keep file associations and override web handlers.
profile=/usr/share/kde-settings/kde-profile/default/xdg/kde-mimeapps.list
sed -i '/^application\/x-rpm=/d; /org.mozilla.firefox.desktop/d' "$profile"
install -Dm0644 /usr/share/applications/gnome-mimeapps.list /etc/xdg/kde-mimeapps.list
cat >> /etc/xdg/kde-mimeapps.list <<'EOF'
application/vnd.flatpak=org.kde.discover.desktop;
application/vnd.flatpak.ref=org.kde.discover.desktop;
application/vnd.flatpak.repo=org.kde.discover.desktop;
x-scheme-handler/appstream=org.kde.discover.urlhandler.desktop;
x-scheme-handler/flatpak+https=org.kde.discover.flatpak.desktop;
EOF

# Only the shared updater should schedule background transactions. Keep
# firmware in Firmware and hide Discover's unused update scheduler settings.
rm /usr/lib64/qt6/plugins/discover/fwupd-backend.so \
   /usr/share/applications/kcm_updates.desktop
find /usr/lib64/qt6/plugins -name kcm_updates.so -delete
sed -i '/^\[Desktop Entry\]$/a NotShowIn=KDE;' /usr/share/applications/org.gnome.Software.desktop
# plasma-workspace.target runs before graphical-session.target, while
# gnome-software.service runs after it. Avoid an ordering cycle at login.
systemctl --global add-wants graphical-session.target gnome-software.service
test -L /etc/systemd/user/graphical-session.target.wants/gnome-software.service

# Breeze lacks these two GTK icons used by Mertensia System and notifications.
mkdir -p /usr/share/icons/hicolor/scalable/status
for source in /usr/share/icons/Adwaita/symbolic/{status/software-update-available,legacy/system-software-install}-symbolic.svg; do
  test -s "$source"
  ln -s "$source" /usr/share/icons/hicolor/scalable/status/
done
gtk-update-icon-cache -f /usr/share/icons/hicolor

# Keep the password prompt independent of the desktop image on slow VMs.
test -f /usr/share/plasma/wallpapers/org.kde.color/contents/config/main.xml
install -Dm0644 "$build/plasma/kscreenlockerrc" /etc/xdg/kscreenlockerrc

# Reuse the same wallpaper pairs as GNOME, including dark mode variants.
for name in quiet-bloom petal-contours violet-hour; do
  package=/usr/share/wallpapers/mertensia-$name
  mkdir -p "$package/contents/"{images,images_dark}
  title=${name//-/ }
  printf '{"KPlugin":{"Id":"mertensia-%s","Name":"%s"}}\n' "$name" "${title@u}" > "$package/metadata.json"
  for variant in light dark; do
    directory=images
    if [[ "$variant" == dark ]]; then directory=images_dark; fi
    source="/usr/share/backgrounds/mertensia/$name-$variant.png"
    test -s "$source"
    ln -s "$source" "$package/contents/$directory/3840x2160.png"
  done
done
# kde-settings-plasma also installs launcher setup scripts for the three
# absent Fedora themes and a dangling alias for their wallpaper.
rm -rf /usr/share/plasma/look-and-feel/org.fedoraproject.fedora{,dark,light}.desktop
rm -f /usr/share/wallpapers/Fedora
profile=/usr/share/kde-settings/kde-profile/default/xdg
sed -i 's/^LookAndFeelPackage=.*/LookAndFeelPackage=org.kde.breeze.desktop/' "$profile/kdeglobals"
sed -i 's|/wallpapers/Fedora/|/wallpapers/mertensia-quiet-bloom/|g' "$profile/kscreenlockerrc"
defaults=/usr/share/plasma/look-and-feel/org.kde.breeze.desktop/contents/defaults
sed -i 's/^Image=Next$/Image=mertensia-quiet-bloom/' "$defaults"
grep -Fxq Image=mertensia-quiet-bloom "$defaults"

python3 "$build/check-desktop-policy.py"
dnf clean all
rm -rf /run/dnf /run/tuned /run/selinux-policy /var/lib/dnf/repos
python3 "$build/locked-rpms.py" clean-state
find /var/log -type f -delete
