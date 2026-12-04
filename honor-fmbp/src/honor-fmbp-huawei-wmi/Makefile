# One module, one source per supported kernel series: huawei-wmi-<VERSION>.<PATCHLEVEL>.c
# (see README.md). dkms only builds for those series (BUILD_EXCLUSIVE_KERNEL).
obj-m := huawei-wmi.o
huawei-wmi-y := huawei-wmi-$(VERSION).$(PATCHLEVEL).o
# KVER is passed by dkms as $kernelver so apt-time rebuilds target the NEW
# kernel, not the running one (uname -r is only the interactive fallback).
KVER ?= $(shell uname -r)
KDIR ?= /lib/modules/$(KVER)/build
all:
	$(MAKE) -C $(KDIR) M=$(CURDIR) modules
clean:
	$(MAKE) -C $(KDIR) M=$(CURDIR) clean
