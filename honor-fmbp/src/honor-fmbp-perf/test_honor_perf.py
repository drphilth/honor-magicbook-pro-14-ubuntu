# SPDX-License-Identifier: GPL-2.0-or-later
"""Self-contained offline unit tests for honor-perfd and honor-perf."""

import errno
import hashlib
import importlib.util
import lzma
import os
import socket
import struct
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), HERE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


daemon = load('honor-perfd')
cli = load('honor-perf')


def pack_segment(kind, data):
    header = bytearray(148)
    struct.pack_into('<HH', header, 0, 0x1fe5, 148)
    header[108:140] = hashlib.sha256(data).digest()
    struct.pack_into('<I4s', header, 140, len(data), kind)
    return bytes(header) + data


def pack_apat_v2(rows):
    buf = bytearray()
    buf += struct.pack('<IQ', 4, 2)  # revision 2
    for row_id, name, device, domain, action, value in rows:
        buf += struct.pack('<IQ', 4, row_id)
        for text in (name, device):
            raw = text.encode('ascii') + b'\0'
            buf += struct.pack('<IQ', 8, len(raw)) + raw
        buf += struct.pack('<IQ', 4, domain)
        raw_action = action.encode('ascii') + b'\0'
        buf += struct.pack('<IQ', 8, len(raw_action)) + raw_action
        buf += struct.pack('<IQ', 4, value)
    return bytes(buf)


def build_synthetic_vault(overrides=None):
    values = dict(daemon.FALLBACK)
    if overrides:
        values.update(overrides)
    rows = [
        (idx, name, r'\_SB_.PC00.TCPU', 9, 'PL2PowerLimit', mw)
        for idx, (name, mw) in enumerate(values.items(), start=1)
    ]
    apat = pack_apat_v2(rows)
    key = daemon.APAT
    keys_payload = (
        struct.pack('<HII', 0xa0d8, 0, len(key))
        + key
        + struct.pack('<II', 7, len(apat))
        + apat
    )
    repo = pack_segment(b'KEYS', keys_payload)
    compressed = lzma.compress(repo, format=lzma.FORMAT_ALONE)
    return pack_segment(b'REPO', compressed)


class VaultTests(unittest.TestCase):
    def test_parse_225h_and_285h_vaults(self):
        v225 = daemon.parse_vault(build_synthetic_vault())
        self.assertEqual(
            [v225[k] for k in ('Normal', 'Perf', 'Normal_30C', 'Perf_30C')],
            [72000, 77000, 60000, 75000],
        )
        v285 = daemon.parse_vault(build_synthetic_vault({'Perf': 115000}))
        self.assertEqual(v285['Perf'], 115000)

    def test_truncated_vault_raises(self):
        blob = build_synthetic_vault()
        with self.assertRaises(ValueError):
            daemon.parse_vault(blob[:-1])

    def test_live_sysfs_vault_if_present(self):
        if daemon.VAULT.exists() and os.access(daemon.VAULT, os.R_OK):
            parsed = daemon.parse_vault(daemon.VAULT.read_bytes())
            self.assertGreaterEqual(parsed['Perf'], parsed['Normal'])

    def test_safety_precedes_ac_profiles_and_dc_limit(self):
        targets = daemon.parse_vault(build_synthetic_vault())
        oem = [2, 2, 1, 0, 1, 0, 2, 0, 0]
        for expected, index, next_value in (
            (14500, 6, 1), (14000, 4, 0), (30000, 6, 0),
            (12000, 0, 1), (40000, 0, 0),
        ):
            for ac in (0, 1):
                self.assertEqual(daemon.target(ac, oem, targets), expected)
            oem[index] = next_value
        self.assertEqual(daemon.target(0, oem, targets), 50000)
        self.assertEqual(daemon.target(1, oem, targets), 60000)
        oem[1] = 1
        self.assertEqual(daemon.target(1, oem, targets), 72000)
        oem[1:3] = [0, 2]
        self.assertEqual(daemon.target(1, oem, targets), 75000)
        oem[2] = 0
        self.assertEqual(daemon.target(1, oem, targets), targets['Default'])


class InterfaceTests(unittest.TestCase):
    def test_wmi_uses_second_buffer(self):
        arg, call = Mock(), Mock()
        call.read_text.return_value = '[{0x00,0x00,0x00,0x00},{0x00,0x01,0xff}]'
        with patch.object(daemon, 'WMI') as root:
            root.__truediv__.side_effect = {'arg': arg, 'call': call}.__getitem__
            self.assertEqual(daemon.wmi(0x0e04), [0, 1, 255])
            arg.write_text.assert_called_once_with('0xe04\n')
            call.read_text.return_value = '[{0x00},{0x01,0x00}]'
            with self.assertRaisesRegex(ValueError, 'rejected'):
                daemon.wmi(0x0e04)

    def test_kmsg_codes_and_overrun(self):
        records = [OSError(errno.EPIPE, 'overrun'), b'unrelated kernel record']
        for code in (0, 1, 5, 6, 7):
            records.append(f'4,42,1234,-;huawei-wmi: Unknown key pressed, code: 0x02a{code}'.encode())
        with patch.object(daemon.os, 'read', side_effect=[*records, BlockingIOError()]):
            self.assertEqual(list(daemon.read_events(123)), [0, 1, 5, 6])

    def test_dmi_gate(self):
        with patch.object(daemon, 'DMI') as root:
            vendor, product = Mock(), Mock()
            vendor.read_text.return_value = 'HONOR\n'
            product.read_text.return_value = 'FMB-P\n'
            root.__truediv__.side_effect = {'sys_vendor': vendor, 'product_name': product}.__getitem__
            daemon.check_dmi()
            product.read_text.return_value = 'OTHER\n'
            with self.assertRaisesRegex(RuntimeError, 'Unsupported machine'):
                daemon.check_dmi()

    def test_config_validation(self):
        with patch.dict(os.environ, {'HONOR_PERF_AUTO_HIGH_THRESHOLD': '75', 'HONOR_PERF_NOTIFY': '0'}, clear=True):
            cfg = daemon.load_config()
            self.assertEqual(cfg['auto_high_threshold'], 75)
            self.assertFalse(cfg['notify'])
            self.assertEqual(cfg['ac_balanced_epp'], '64')
        with patch.dict(os.environ, {'HONOR_PERF_AUTO_HIGH_THRESHOLD': '10'}, clear=True):
            with self.assertRaises(ValueError):
                daemon.load_config()

    def test_config_error_names_the_variable(self):
        with patch.dict(os.environ, {'HONOR_PERF_IMOK_INTERVAL': '4s'}, clear=True):
            with self.assertRaisesRegex(ValueError, 'HONOR_PERF_IMOK_INTERVAL'):
                daemon.load_config()

    def test_main_exit_codes_prevent_restart_loops(self):
        # honor-perf.service: RestartPreventExitStatus=69 78
        unit = (HERE / 'honor-perf.service').read_text()
        self.assertIn('RestartPreventExitStatus=69 78', unit)
        with self.assertLogs(level='ERROR'):
            with patch.dict(os.environ, {'HONOR_PERF_IMOK_INTERVAL': 'x'}, clear=True):
                self.assertEqual(daemon.main(), daemon.EXIT_CONFIG)
            with patch.dict(os.environ, {}, clear=True), \
                    patch.object(daemon, 'check_dmi', side_effect=RuntimeError('Unsupported machine')):
                self.assertEqual(daemon.main(), daemon.EXIT_UNAVAILABLE)
        self.assertEqual((daemon.EXIT_UNAVAILABLE, daemon.EXIT_CONFIG), (69, 78))

    def test_kernel_lockdown(self):
        lockdown = Mock()
        with patch.object(daemon, 'LOCKDOWN', lockdown):
            for text, expected in (
                ('[none] integrity confidentiality\n', None),
                ('none [integrity] confidentiality\n', 'integrity'),
                ('none integrity [confidentiality]\n', 'confidentiality'),
            ):
                lockdown.read_text.return_value = text
                self.assertEqual(daemon.kernel_lockdown(), expected)
            lockdown.read_text.side_effect = FileNotFoundError
            self.assertIsNone(daemon.kernel_lockdown())

    def test_lockdown_exits_without_restart(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(daemon, 'check_dmi'), \
                patch.object(daemon, 'kernel_lockdown', return_value='integrity'), \
                self.assertLogs(level='ERROR') as logs:
            self.assertEqual(daemon.main(), daemon.EXIT_UNAVAILABLE)
        self.assertIn('Secure Boot', logs.output[0])

    def test_ac_balanced_epp_validation(self):
        for good in ('', '64', '0', '255', 'balance_power'):
            with patch.dict(os.environ, {'HONOR_PERF_AC_BALANCED_EPP': good}, clear=True):
                self.assertEqual(daemon.load_config()['ac_balanced_epp'], good)
        for bad in ('256', '-1', '6 4', 'turbo'):
            with patch.dict(os.environ, {'HONOR_PERF_AC_BALANCED_EPP': bad}, clear=True):
                with self.assertRaisesRegex(ValueError, 'HONOR_PERF_AC_BALANCED_EPP'):
                    daemon.load_config()

    def test_restore_ac_balanced_epp_only_replaces_balanced(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            values = {'policy0': 'balance_performance', 'policy1': '128',
                      'policy2': 'power', 'policy3': 'performance'}
            for policy, value in values.items():
                (root / policy).mkdir()
                (root / policy / 'energy_performance_preference').write_text(value + '\n')
            with patch.object(daemon, 'CPUFREQ', root):
                daemon.restore_ac_balanced_epp('64')
            after = {p: (root / p / 'energy_performance_preference').read_text().strip()
                     for p in values}
            self.assertEqual(after, {'policy0': '64', 'policy1': '64',
                                     'policy2': 'power', 'policy3': 'performance'})

    def test_set_epp_only_replaces_listed_values(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            values = {'policy0': '64', 'policy1': 'power'}
            for policy, value in values.items():
                (root / policy).mkdir()
                (root / policy / 'energy_performance_preference').write_text(value + '\n')
            with patch.object(daemon, 'CPUFREQ', root):
                daemon.set_epp(0, 0, '64', only=daemon.SMART_BALANCED_EPP + ('64',))
            after = {p: (root / p / 'energy_performance_preference').read_text().strip()
                     for p in values}
            self.assertEqual(after, {'policy0': 'balance_performance', 'policy1': 'power'})

    def test_imok_only_writes_when_thermald_active(self):
        fake_imok = Mock()
        fake_imok.exists.return_value = True
        with patch.object(daemon, 'IMOK', fake_imok):
            with patch.object(daemon, 'thermald_active', return_value=False):
                daemon.ping_imok()
                fake_imok.write_text.assert_not_called()
            with patch.object(daemon, 'thermald_active', return_value=True):
                daemon.ping_imok()
                fake_imok.write_text.assert_called_once_with('0\n')

    def test_set_power_profile_dbus_and_fallback(self):
        with patch.object(daemon.subprocess, 'run') as run:
            daemon.set_power_profile('performance')
            run.assert_called_once()
            argv = run.call_args.args[0]
            self.assertEqual(argv[:4], [
                '/usr/bin/busctl', 'set-property',
                'org.freedesktop.UPower.PowerProfiles',
                '/org/freedesktop/UPower/PowerProfiles',
            ])
            self.assertEqual(argv[-3:], ['ActiveProfile', 's', 'performance'])

        with patch.object(
            daemon.subprocess,
            'run',
            side_effect=[FileNotFoundError('no busctl'), FileNotFoundError('no busctl'), None],
        ) as run:
            daemon.set_power_profile('balanced')
            self.assertEqual(run.call_count, 3)
            self.assertEqual(run.call_args.args[0], ['/usr/bin/powerprofilesctl', 'set', 'balanced'])

        with patch.object(daemon.subprocess, 'run', side_effect=FileNotFoundError('missing')):
            daemon.set_power_profile('balanced')


class PowerProfileReadTests(unittest.TestCase):
    def test_get_power_profile(self):
        ok = Mock(stdout='s "power-saver"\n')
        with patch.object(daemon.subprocess, 'run', return_value=ok) as run:
            self.assertEqual(daemon.get_power_profile(), 'power-saver')
            self.assertEqual(run.call_args.args[0][:2], ['/usr/bin/busctl', 'get-property'])
        with patch.object(
            daemon.subprocess, 'run',
            side_effect=[FileNotFoundError, FileNotFoundError, Mock(stdout='balanced\n')],
        ):
            self.assertEqual(daemon.get_power_profile(), 'balanced')
        with patch.object(daemon.subprocess, 'run', side_effect=FileNotFoundError):
            self.assertIsNone(daemon.get_power_profile())


class ErrorLogTests(unittest.TestCase):
    def test_repeats_logged_once_and_recovery_noted(self):
        errors = daemon.ErrorLog()
        with self.assertLogs(level='INFO') as logs:
            for _ in range(3):
                try:
                    raise FileNotFoundError(2, 'No such file', '/sys/kernel/debug/huawei-wmi/arg')
                except Exception as exc:
                    errors.report(exc)
            errors.ok()
            errors.ok()
            try:
                {}['missing']
            except Exception as exc:
                errors.report(exc)
        levels = [line.split(':')[0] for line in logs.output]
        self.assertEqual(levels, ['WARNING', 'INFO', 'ERROR'])
        self.assertIn('Traceback', logs.output[2])

    def test_serve_client_survives_unexpected_error(self):
        listener, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        controller = Mock()
        controller.last_state = None
        controller.update.side_effect = KeyError('uid 1234')
        fake_listener = Mock()
        fake_listener.accept.return_value = (listener, None)
        client.sendall(b'status')
        with self.assertLogs(level='ERROR') as logs:
            daemon.serve_client(fake_listener, controller)
        controller.update.assert_called_once_with('status')
        self.assertTrue(client.recv(4096).startswith(b'ERR internal error'))
        self.assertIn('KeyError', logs.output[0])
        client.close()


class StatusTests(unittest.TestCase):
    def test_status_served_from_last_poll(self):
        controller = Mock()
        controller.last_state = (0, 1, 80, (0,) * 9)
        controller.status.return_value = 'Smart Mode · AC 80%'
        listener, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        fake_listener = Mock()
        fake_listener.accept.return_value = (listener, None)
        client.sendall(b'status')
        daemon.serve_client(fake_listener, controller)
        self.assertEqual(client.recv(4096), b'OK Smart Mode \xc2\xb7 AC 80%')
        controller.update.assert_not_called()
        client.close()

    def test_status_marks_fallback_pl2_table(self):
        with patch.object(daemon, 'limits', return_value='PL1 65W / PL2 72W'):
            state = (0, 1, 80, (0,) * 9)
            fallback = daemon.Controller(daemon.FALLBACK)
            self.assertIn('fallback', fallback.status(state))
            parsed = daemon.Controller(dict(daemon.FALLBACK))
            self.assertNotIn('fallback', parsed.status(state))


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.mode, self.ac, self.capacity = 0, 1, 90
        self.sleep_offset = 0
        self.oem = [0] * 9
        self.notify = Mock()
        self.profile = Mock()
        self.current_profile = Mock(return_value='power-saver')
        self.epp = Mock()
        self.restore_epp = Mock()
        self.imok = Mock()
        self.stub = Mock(side_effect=self.set_mode)
        pl2 = Mock()
        pl2.read_text.return_value = '50000000'
        pl2.write_text.side_effect = lambda text: setattr(pl2.read_text, 'return_value', text)
        pl1 = Mock()
        pl1.read_text.return_value = '65000000'
        self.pl2 = pl2
        self.pl1 = pl1
        self.enterContext(patch.multiple(
            daemon,
            snapshot=self.snapshot,
            wmi=self.stub,
            set_power_profile=self.profile,
            get_power_profile=self.current_profile,
            notify=self.notify,
            set_epp=self.epp,
            restore_ac_balanced_epp=self.restore_epp,
            ping_imok=self.imok,
            PL2=pl2,
            PL1=pl1,
        ))
        self.enterContext(patch.object(daemon.Controller, 'offset', lambda _: self.sleep_offset))
        self.controller = daemon.Controller(daemon.FALLBACK, config={'auto_high_threshold': 75})
        self.update = self.controller.update

    def snapshot(self):
        oem = self.oem.copy()
        oem[1 + self.mode] = 1
        return self.mode, self.ac, self.capacity, tuple(oem)

    def set_mode(self, arg):
        self.assertIn(arg, (0x000f04, 0x010f04))
        self.mode = arg >> 16

    def test_manual_default_does_not_auto_switch(self):
        ctrl = daemon.Controller(daemon.FALLBACK)  # default threshold = 0
        ctrl.update()
        self.stub.assert_not_called()
        self.assertEqual(self.pl2.read_text(), '72000000')
        self.assertIn('manual', ctrl.update('status'))

    def test_boot_and_stub_echo(self):
        self.update()
        self.update(event=1)
        self.stub.assert_called_once_with(0x010f04)
        self.imok.assert_called_once()
        self.profile.assert_called_once_with('performance')
        self.notify.assert_called_once_with('Enabled High Performance (PL1 65W / PL2 77W)')

    def test_boot_keeps_saved_profile_in_smart_mode(self):
        ctrl = daemon.Controller(daemon.FALLBACK)  # manual, stays in Smart Mode
        ctrl.update()
        self.profile.assert_not_called()  # user's power-saver survives the start
        self.mode = 1
        ctrl.update(event=1)  # Fn+P
        self.mode = 0
        ctrl.update(event=0)
        self.assertEqual([c.args[0] for c in self.profile.call_args_list], ['performance', 'balanced'])

    def test_boot_keeps_saved_profile_epp(self):
        ctrl = daemon.Controller(daemon.FALLBACK)
        ctrl.update()
        self.epp.assert_not_called()  # power-saver's EPP survives the start
        ctrl.update()
        self.epp.assert_not_called()
        self.mode = 1
        ctrl.update(event=1)
        self.epp.assert_called_once_with(1, 1, '64')

    def test_boot_unconfirmed_odvp_keeps_saved_profile_epp(self):
        self.oem[4] = 1  # EC in Smart Mode (0), ODVP not yet confirmed
        ctrl = daemon.Controller(daemon.FALLBACK)
        ctrl.update()
        self.epp.assert_not_called()
        self.oem[4] = 0  # confirmed on next poll
        ctrl.update()
        self.epp.assert_not_called()
        self.profile.assert_not_called()

    def test_power_supply_change_keeps_profile_epp(self):
        self.current_profile.return_value = 'balanced'
        ctrl = daemon.Controller(daemon.FALLBACK)
        ctrl.update()
        self.epp.assert_called_once_with(0, 1, '64')
        self.ac = 0
        ctrl.update()  # unplugged in Smart Mode: only replace balanced values
        only = self.epp.call_args.kwargs['only']
        self.assertEqual(self.epp.call_args.args, (0, 0, '64'))
        self.assertIn('balance_performance', only)
        self.assertIn('64', only)
        self.assertNotIn('power', only)
        self.assertNotIn('performance', only)
        self.ac, self.mode = 1, 1
        ctrl.update(event=1)  # a mode change still writes unconditionally
        self.assertEqual(self.epp.call_args, ((1, 1, '64'),))

    def test_boot_balanced_profile_gets_ac_epp(self):
        self.current_profile.return_value = 'balanced'
        ctrl = daemon.Controller(daemon.FALLBACK)
        ctrl.update()
        self.profile.assert_not_called()
        self.epp.assert_called_once_with(0, 1, '64')

    def test_boot_resets_stale_performance_profile(self):
        self.current_profile.return_value = 'performance'
        ctrl = daemon.Controller(daemon.FALLBACK)
        ctrl.update()
        self.profile.assert_called_once_with('balanced')

    def test_ac_smart_mode_restores_epp_after_profile_change(self):
        self.current_profile.return_value = 'balanced'
        ctrl = daemon.Controller(daemon.FALLBACK)
        ctrl.update()                       # first poll: EPP set once via set_epp
        self.epp.assert_called_once()
        self.restore_epp.assert_not_called()
        ctrl.update()                       # steady AC Smart Mode: check every poll
        self.restore_epp.assert_called_once_with('64')
        self.mode = 1
        ctrl.update(event=1)                # High Performance: leave EPP alone
        self.assertEqual(self.restore_epp.call_count, 1)

    def test_boot_already_high(self):
        self.mode = 1
        self.update()
        self.stub.assert_not_called()
        self.notify.assert_not_called()
        self.assertEqual(self.pl2.read_text(), '77000000')

    def test_manual_balanced_hysteresis_and_resume(self):
        self.update()
        self.mode = 0
        self.update(event=0)
        self.assertTrue(self.controller.manual_balanced_override)
        self.sleep_offset += 90
        for self.capacity in (90, 74, 75, 73, 75):
            self.update()
        self.assertEqual(self.mode, 0)
        self.capacity = 72
        self.update()
        self.assertFalse(self.controller.manual_balanced_override)
        self.capacity = 75
        self.update()
        self.assertEqual(self.stub.call_count, 2)
        self.assertEqual(self.mode, 1)

    def test_cli_balanced_echo_and_auto(self):
        self.update()
        self.update('balanced')
        self.update(event=0)
        self.assertEqual(self.notify.call_count, 2)
        self.assertIn('manual-override', self.update('status'))
        self.update('auto')
        self.assertEqual(self.mode, 1)
        self.update('toggle')
        self.assertEqual(self.mode, 0)
        self.assertTrue(self.controller.manual_balanced_override)

    def test_plug_and_unplug(self):
        self.update()
        self.ac, self.mode = 0, 0
        self.update(event=0)
        self.assertFalse(self.controller.manual_balanced_override)
        self.assertIn('PL2 50W', self.notify.call_args.args[0])
        self.ac = 1
        self.update()
        self.assertEqual(self.mode, 1)
        self.update('balanced')
        self.ac = 0
        self.update()
        self.ac = 1
        self.update()
        self.assertEqual(self.mode, 1)

    def test_ac_threshold_crossing(self):
        self.capacity = 74
        self.update()
        self.stub.assert_not_called()
        self.capacity = 75
        self.update()
        self.assertEqual(self.mode, 1)

    def test_resume_with_ec_reset(self):
        self.update()
        self.mode = 0
        self.sleep_offset += 90
        self.update()
        self.assertEqual(self.mode, 1)
        self.assertFalse(self.controller.manual_balanced_override)

    def test_fault_appears_without_a_mode_change(self):
        self.update()
        self.oem[6] = 2
        self.update()
        self.assertEqual(self.pl2.read_text(), '14500000')
        self.notify.assert_called_once()

    def test_fn_p_high_and_restrictions(self):
        self.capacity = 35
        self.update()
        self.mode = 1
        self.update(event=1)
        self.assertIn('PL2 77W', self.notify.call_args.args[0])
        self.ac, self.mode, self.capacity = 0, 0, 19
        self.update()
        for event, text in ((5, 'firmware restriction'), (6, 'battery >= 20%')):
            self.update(event=event)
            msg = self.notify.call_args.args[0]
            self.assertIn(text, msg)
            self.assertIn('Smart Mode, Battery 19%', msg)
        with self.assertRaisesRegex(ValueError, 'requires AC power'):
            self.update('high')
        self.stub.assert_not_called()

    def test_cli_socket_round_trip(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
            listener.bind('')
            listener.listen()
            self.enterContext(patch.object(cli, 'SOCKET', listener.getsockname()))
            self.enterContext(patch.object(daemon, 'active_uids', return_value={os.getuid()}))
            for command in ('high', 'status', 'balanced', 'toggle', 'auto'):
                thread = threading.Thread(target=daemon.serve_client, args=(listener, self.controller))
                thread.start()
                try:
                    self.assertIn('PL2', cli.request(command))
                finally:
                    thread.join(1)
                self.assertFalse(thread.is_alive())


if __name__ == '__main__':
    unittest.main(verbosity=2)
