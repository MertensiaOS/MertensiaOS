# Accounts and encrypted homes

Give each person their own account to keep their files and settings separate.
Their sign-in password unlocks their encrypted home folder.

Back up important files while signed in and keep the backup separate from the
computer.

## Open Accounts

Open **Mertensia System → Accounts** or **Settings → System → Accounts**. Select
your account to change your picture, name or language.

## Add a user

Sign in as an administrator, open **Accounts** and choose **Add User**. Enter
the new user's name, username and password. Choose whether they should have
administrator access, then create the account. The user can sign in with that
password when their profile appears on the sign-in screen.

Administrators can also change account types, disable sign-in or remove users.
Sign the user out before removal, and back up anything you want to keep.
Removing the account permanently deletes its encrypted home and files.

## Check or expand encrypted storage

Open an account and look under **Encrypted storage**. A new home reserves space
on the system disk so it can open even when another user stays signed in. The
reservation stays in place after sign-out. Deleting personal files frees space
inside that home.

The system checks active homes about once a minute and expands them when space
runs low. Before copying a large file, an administrator can select **Expand…**
while the user is signed in. Refresh the profile to check the new size. Each
expansion permanently reserves up to 8 GiB more for that account. If there is
too little space left for the operating system, the system declines new
reservations. You can still free space inside your own home.

If a desktop warning says the disk may be too full to unlock another home, save
your work and sign out before someone else signs in. Ask an administrator to
check space for all accounts. The warning does not block switching.

If the profile says **Unmanaged home**, the account uses different storage
settings. Older homes can take up more disk space at sign-in. On a computer with
limited space, sign out before another user signs in. Back up important files
before changing storage settings.

## Change your password

Open **Accounts** and select your own account. Next to **Password**, select
**Change…**. Enter your current password and choose a new one with at least
eight characters.

If the login keyring still asks for a password afterward, try the password you
used before the change. The keyring stores saved passwords for apps.

## Plan for a forgotten password

The root recovery key unlocks the system volume. Your account password unlocks
your home, and administrators cannot reset a forgotten encrypted-home password.
See [Recovery and backups](recovery.md#homes-and-account-passwords) for backup
and recovery guidance.
