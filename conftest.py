# pytest: only the tests in tests/, never the old copies a software update keeps in update-backup/.
collect_ignore = ["update-backup", "library"]
