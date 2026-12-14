# ES47 silent hang: root cause, fix, and how we got there

Status: **root cause found 2026-11-12; fix sent upstream 2026-12-13 (v2).** This
document records the cause, the fix, the evidence, and every major line of
investigation that led there, including the ones that turned out to be wrong.
The working documents of the earlier theories are not published.

Sources: the investigation's notes and hang write-ups (unpublished)
and the author's Linux branches (`megalith-capture`,
`spinlock-livelock-debug`, `marvel-csr-dump`, `tru64-llsc`, `wedgewatch`,
`marvel-pal-rendezvous-fix`). Commit IDs below refer to those branches unless
they say otherwise; they are not in a public tree. Where this document
interprets old evidence in light of the root cause, it says so.

---

## 1. Summary

**Symptom.** The test machine, megalith (AlphaServer ES47, two 1.3 GHz EV7z
CPUs, 8 GB, SRM V7.3-11, an AGP Radeon 7500), running
Linux froze silently: no oops, no panic, no lockup detector, no machine check
logout frame. Some time later the CMM printed
`~CMM-E-(srom_poll) EV7 <n> in hp:<n> sp:<n> needs to be reset` and reset
the partition. The hang dated back to at least 2010 ("never been stable"), and
survived replacement of every replaceable part.

**Cause.** The SRM console leaves a CPU rendezvous flag set at **physical
address 0x140** when it boots the OS. It sets the flag at power-on when it
has found a graphics controller, a Memory Channel adapter or a Digi DataFire
card (section 9.1); on this machine the Radeon is the trigger. The UNIX
PALcode's interval timer
handler checks that flag every 128 ticks. While it is non-zero, every CPU
other than the primary acknowledges `RBOX_INT<23>` and then **spins inside
PALcode, with no timeout, until `RBOX_INT<22>` (HALT) or `<23>` is set
again**. The primary sets `<23>` on the other CPUs from its own 128th tick.
So under Linux, CPU1 stops at an arbitrary instruction every ~128 ms and waits
for CPU0's next 128th tick to release it.

If CPU1 parks while holding something CPU0 then spins on **with interrupts
disabled**, CPU0 never takes the tick that would release CPU1, and both CPUs
stop forever. The reliable trigger: CPU1 parks inside `wait4()`'s
`read_lock(&tasklist_lock)` section while CPU0 spins in
`write_lock_irq(&tasklist_lock)` from `release_task()`, `exit_notify()` or
`copy_process()`.

**Proof.** On one boot, writing 0 to phys 0x140 through `/dev/mem` let
`churnseq.sh 300 clonenosig` complete its full 300 s for the first time ever.
Writing 1 back on the same boot wedged it about 30 s later.

**Fix.** The series "alpha: marvel: stop the console from parking secondary
CPUs", sent to linux-alpha on 2026-12-13
(v2: <https://lore.kernel.org/r/20261213-marvel-pal-rendezvous-fix-v2-0-3d848b6ea719@gmail.com>),
based on the alpha tree's `for-next`. Patch 1 clears phys 0x140 from
`marvel_init_arch()`, before the interval timer starts, when no CPU can be
parked yet. Patch 2 repeats from a kernel timer the one other thing the flag
enabled, a periodic read of each IO7's `POx_SCRATCH` (section 9.2), with a
`marvel_io7_poke=0` parameter to turn it off. As of this writing v2 of the
series, which addresses the first review comments, is under review.

**Validation.** Before the fix `churnseq.sh 300 clonenosig` wedged within 3
to 40 s. The first version of the fix (section 2.5) passed 300 s (about 1.9
million processes) and then 1200 s; with the follow-up patches it passed 3 h
after a warm boot and 3 h after a cold power-on. The submitted version passed
30 minutes from a cold power-on with the IO7 reads on, and a cold boot with
`maxcpus=1` also clears the flag. `shutdown -h` returns to a working
`P00>>>`, and booting again from that prompt without a power cycle brings up
both CPUs with the flag already clear, so the console sets it only at
power-on and does not need it to start secondaries.

---

## 2. The mechanism in detail

All addresses are PAL-relative offsets in the UNIX PALcode V2.08-19, which is
at file offset 0x10000 in `srmfw_v73-11_inflated.bin` (file offset 0 is the
VMS PALcode; the console copies the UNIX PAL to phys 0x40000 and
0x4_0004_0000).

### 2.1 Interval timer handler

- Interrupt vector 0x680 reads ISUM and dispatches at 0x4c80. EI lines go to
  0x6400; `RBOX_INT<15>` (INTT, the interval timer) goes via 0x658c to the
  timer handler at **0x66ec**.
- The handler acknowledges INTT (W1C `1<<15` to `RBOX_INT`), then at 0x68c8
  increments a per-CPU tick counter at `480(a5)` and at 0x68d8 tests
  `counter & 0x7f`. Non-zero means the normal exit at 0x6af8. So every 128th
  tick falls through to the rendezvous code.

### 2.2 Rendezvous on the 128th tick

- 0x69f4: `base = *(424(a5))` (0 on this machine), `flag = *(base + 320)`,
  that is **phys 0x140**. If zero, exit normally.
- 0x6a00-0x6a10: compare this CPU's ID (`144(a5)`) with `*(base + 256)`,
  **phys 0x100** (primary CPU ID, 0).
- Primary: loop 0x6a3c-0x6a9c over the CPU bitmap at `base + *(base + 304)`
  (phys 0x130 holds 0x271d04; the bitmap there is 0x3) and write `1 << 23` to
  each other CPU's `RBOX_IREQ` (CSR offset 0x70).
- Non-primary (0x6ab0): W1C `RBOX_INT<23>`, then **spin at 0x6aec-0x6af4**:

  ```
  0x6aec: hw_ldq/p t6, 0(t5)    ; read RBOX_INT
          and      t6, t4, t6   ; mask bits 22 | 23
          beq      t6, 0x6aec
  ```

  No timeout, no stores, interrupts not taken (we are already in PALcode).

- The UNIX PAL only ever reads offset 320 of the console area; the stores to
  offset 320 elsewhere in the PAL are unrelated structures. The console's
  `show_version` sets the flag (section 9.1). The bitmaps the console area
  points to are `cpu_mask` and `galaxy_iop_mask` (section 9.2).

### 2.3 Live state under Linux (before the fix)

Sampled through `/dev/mem` on a healthy boot: `0x100 = 0`,
`0x130 = 0x271d04`, `0x138 = 0x280e58`, `0x140 = 1`, `0x148 = 0x280e38`.
0x140 was 1 in all 168,043 idle samples and 158,967 samples taken during a
console flood. Linux never touched it.

### 2.4 The deadlock

1. CPU1 is in `wait4()` walking its children with `tasklist_lock` held for
   read (`do_wait` -> `wait_consider_task` -> `wait_task_zombie`).
2. CPU1 takes its 128th tick and parks in the PAL spin, still holding the read
   lock.
3. CPU0, before its own 128th tick, enters
   `write_lock_irq(&tasklist_lock)` (reaping in `release_task()`, or in
   `exit_notify()` / `copy_process()`): IPL 7, spinning for the reader.
4. CPU0 now takes no interrupts, so its 128th tick never comes, so it never
   sends `<23>`, so CPU1 never leaves the spin and never drops the read lock.

The wedge needs both CPUs creating and reaping processes at once, which is
exactly what `clonenosig` does (one parent per CPU, `CLONE_VM` children
without an exit signal, reaped with `wait4`).

### 2.4.1 Why only Linux, and why only here

**The exact condition.** The deadlock does not need "CPU0 waits with
interrupts off". It needs **the primary to spin with its clock interrupt
masked, on something held by a secondary that can still take clock
interrupts**:
- A secondary parks only from its own timer interrupt. So a secondary
  holding a lock with the clock masked cannot park while holding it.
- If CPU0 spins with the clock masked on a lock that every holder also
  takes with the clock masked, nothing goes wrong. The holder cannot be
  parked, finishes, and releases.
- It has to be the primary. A secondary spinning with interrupts off on a
  parked CPU waits only until the primary's next 128th tick. Only the
  primary's missing tick makes the stall permanent.

**Why Tru64 and OpenVMS do not hit it** *(inference from how their locking
is designed, not verified in their code)*.
- *OpenVMS:* every spinlock has an IPL, and acquiring it raises the CPU to
  that IPL. So all holders and all waiters of a lock run at the same IPL.
  Most heavily used locks sit below the clock's IPL, so a waiter still takes
  clock ticks. The few locks above it are held with the clock masked by
  everyone.
- *Tru64:* classic SMP Unix has the same rule, that a lock is always taken
  at the highest priority level any of its users needs. Tru64 also has spin
  timeouts (`locktimeout`, "rws_write_lock: wait timeout"), so a long wait
  becomes a panic rather than a silent hang.
- Either way, a parked secondary is never holding something the primary is
  spinning on with the clock masked.

**Where Linux differs.**
- `tasklist_lock` readers (`wait4()` and friends) hold it with interrupts
  enabled, so CPU1 can park mid-read.
- Writers (`release_task()`, `exit_notify()`, `copy_process()`) spin in
  `write_lock_irq()`, which on Alpha is IPL 7 and masks the clock.

The same shape exists elsewhere:
- any lock that some paths take with interrupts on while others spin on it
  with `_irq`/`_irqsave`;
- any wait by CPU0 for CPU1 with interrupts off, such as a `stop_machine`
  style rendezvous, a cross-CPU call waited on with interrupts disabled, or
  the June `common_shutdown_1` stall (section 3).

**This is intentional in Linux, and correct by Linux's own rules.**
- *Why the lock is shaped this way:* readers can take `tasklist_lock` from
  interrupt context (for example signal delivery through `kill_fasync()`).
  Linux's rwlock lets a reader in on top of a reader already holding it,
  even with a writer waiting. So readers do not need to disable interrupts,
  but writers must, or an interrupt reader on the writer's own CPU would
  deadlock against it. Interrupts-off readers would push latency onto every
  `wait4()` and `/proc` walk.
- *What Linux's rules actually forbid:* waiting with interrupts off for
  something that needs *this* CPU's interrupts, which lockdep checks. They
  allow waiting with interrupts off for another CPU, on the assumption that
  the other CPU makes progress on its own.

**The console rendezvous breaks that assumption.** It makes the secondary's
progress depend on the primary taking an interrupt. Nothing else Linux runs
on creates that dependency:
- vCPU preemption under a hypervisor and x86 SMI/SMM both stop a CPU for a
  while. But the stopped CPU resumes whatever the other CPUs are doing, so a
  spinning waiter sees a slow holder, not a dead one.
- Firmware machine-check rendezvous are released by firmware, not by an
  interrupt the OS can mask.

So the right fix is in the Marvel platform code (turn the rendezvous off),
not in the core kernel's locking.

**Other Alpha platforms.** The rendezvous is in the Marvel (EV7) console's
PALcode, which is the only PALcode examined here. Whether other Alpha
consoles (Tsunami, Wildfire, Titan) carry anything like it was not checked.
Nothing in Linux's long use on Tsunami-class SMP systems suggests they do.
On Marvel it is common-mode: a second ES47 owner reproduced the hang on
Linux 7.0. Because the console sets the flag only when it finds a graphics
controller, a Memory Channel adapter or a DataFire card, a Marvel without
any of these should never see it (not tested). Why the original Marvel port
(about 2003) did not hit it is not known. That console version may not have
set the flag, the machines may have had no graphics card, or the workloads
tested may never have reaped processes on both CPUs at once.

### 2.5 The fix

The submitted patch clears the flag in `marvel_init_arch()`, before the
interval timer is started. At that point no CPU can have taken a 128th tick,
so nothing is parked and nothing needs releasing. The first working version,
`ed560151cd23`, ran later and had to release a parked CPU by hand, which is
the part worth recording:

```c
#define MARVEL_CONSOLE_RENDEZVOUS	0x140UL

static int __init marvel_clear_console_rendezvous(void)
{
	volatile unsigned long *flag;
	int cpu, i;

	if (alpha_mv.init_arch != marvel_init_arch || num_online_cpus() < 2)
		return 0;

	flag = phys_to_virt(MARVEL_CONSOLE_RENDEZVOUS);
	if (!*flag)
		return 0;

	printk(KERN_INFO "marvel: clearing console CPU rendezvous flag (%lx)\n", *flag);
	*flag = 0;
	mb();

	for (i = 0; i < 3; i++) {
		for_each_online_cpu(cpu)
			if (cpu != smp_processor_id())
				write_ev7_csr(cpu, EV7_CSR_OFFSET(RBOX_IREQ), 1UL << 23);
		mdelay(1);
	}
	return 0;
}
late_initcall(marvel_clear_console_rendezvous);
```

Clearing the flag after SMP bring-up needs the release step. An earlier
version (`333244b94007`) only cleared the flag. Boot then stalled right after
the "clearing" message, with a `WARNING: kernel/smp.c:951` from a TLB-flush
cross-call: CPU1 happened to be parked when the flag was cleared, and the
primary no longer releases parked CPUs once the flag is 0. On Marvel the
Linux CPU number is the WHAMI, which is also the PE number `write_ev7_csr()`
takes. Moving the clear to before the timer starts removes the need for the
release.

---

## 3. How the cause explains what we saw

Items marked *(inference)* are my reading of older evidence, not something
re-tested.

| Observation | Explanation |
|---|---|
| Total silence; softlockup, hung-task, RCU, CSD and buddy detectors never fired | CPU0 is at IPL 7 and CPU1 is in PALcode, so nobody ticks. Alpha `sched_clock` is jiffies-based, so every time-based detector is blind. |
| No logout frame, ever, for this class of hang | Nothing machine-checks. CPU1 is executing a legal PAL loop. |
| CMM HALT ineffective; "needs to be reset" | CPU0's IPL 7 IER (`0x2000000000`) still enables EI4, but CPU1's spin polls only `RBOX_INT<22>/<23>`, and the CMM's HALT does not set `<22>`. The CMM's liveness poll times out instead. |
| CPU1 `RBOX_INT = 0x8000` at the wedge (INTT pending, never taken) | CPU1 is inside the PAL timer handler and never returns to take the next tick. |
| CPU1's PAL tick counter frozen at the wedge | Same. |
| OCLA on CPU1 at every wedge: 5 distinct words, period 6 | Bit-identical to a `call_pal rduniq` loop pinned to CPU1: a tight PAL loop. A user loop gave 1895 distinct words, a `getpid` loop 1967. |
| Stall point on CPU1 varies (breadcrumb stages 3, 5, 7, lockdep internals) | The park happens at whatever instruction CPU1 is executing on its 128th tick. |
| Needs a parent reaping children on both CPUs; `waitn`, `pgid`, `thread`, `ctxsw`, `fault`, `forkign` survive | The wedge needs CPU1 parked inside a `tasklist_lock` read section *and* CPU0 entering an IRQs-off write lock on it within the same window. |
| Time to wedge varies from about 1 s to hours | Per-event probability, and *(inference)* the fraction of time CPU1 spends parked depends on the phase between the two CPUs' tick counters, which is fixed for a boot. |
| `maxcpus=1` and a single-CPU partition do not wedge (2026-09-27, 5 h+) | With one CPU in the OS, the only CPU is the primary: it sends releases and never parks. |
| Linux v2.6.32 wedges the same way; an ES45 (EV68, Tsunami) and an x86_64 box do not; a second ES47 does | Behavior of the EV7 console and UNIX PAL, independent of the Linux version and common to every ES47. |
| Every hardware swap, PSU A/B, SRM 7.2 vs 7.3 (identical PAL region), wh64 removal changed nothing | Not a hardware fault. |
| Tru64's RBOX/IMASK/DWR settings did not help | The difference is not in EV7 configuration registers. |
| Lock algorithm changes (ticket locks, qrwlock, backoff on every LL/SC loop) never helped; lockdep never fired | The reader is not running at all; there is no lock-order cycle. |
| 2026-09-29 livelock-debug panic at `_raw_write_lock_irq+0x8c` on `tasklist_lock` | That was the right site: CPU0 waiting for a parked CPU1. The livelock interpretation was wrong. |
| June shutdown stall: CPU0 waits for CPU1 in `common_shutdown_1` on about half of halts; `phase=29` breadcrumb "CPU1 ran its last timer interrupt to completion, then stopped retiring instructions" | *(inference)* The same deadlock. `common_shutdown_1` disabled IRQs on CPU0 before waiting for the secondaries, so a CPU1 parked at that moment was never released. `c8f5066129be` (defer CPU0's IRQ disable until after the wait) "fixed" it by letting CPU0 keep ticking. |
| CMM flags EV7 1 | CPU1 is the parked, unresponsive one. (See section 9 for the cases where EV7 0 was flagged first.) |

---

## 4. Timeline of the investigation

### 4.1 Background (2010 to May 2026)

- The machine has deadlocked "after random amounts of time" since it was
  acquired in 2010; the git test suite always triggered it. Earliest logged
  CMM messages: 2025-08-27 and 2025-09-08 (EV7 1 then EV7 0 flagged, about a
  minute apart).
- Feb to May 2026: SM protocol and CMM reverse engineering (`sm-protocol.md`,
  `cmm-firmware.md`), which produced the SM tool set (now
  marvel-sm-tools) used for everything below.

### 4.2 May to June 2026: SMP and IPI theory (branch `megalith-capture`)

- Theory: a lost edge-triggered IPI deadlocks two CPUs in `csd_lock_wait`.
  Patches: serialize synchronous IPIs (`c943d1b57165`), "fix IPI loss when the
  target is in an interrupt handler" by polling for pending IPI bits in
  `do_entInt` (`5794f7adb492`), a rescued-IPI counter in `/proc/interrupts`
  (`cb6aabdfb268`).
- Real fixes found along the way, some upstream now: Marvel IO7
  `irq_set_status_flags` and lock-ordering fixes (upstream), SMP shutdown
  barriers (`20c6f4183f2e`, approved on the list), remote RTC access in a
  worker instead of an IPI callback (upstream, reworked), deferred boot-CPU
  IRQ disable in `common_shutdown_1`
  (`c8f5066129be`), early kernel gp in `head.S` (`cf5c569ce18d`), plus the
  regset, stackwalk, irqflags, lockdep and generic-entry series that made
  lockdep usable on Alpha.
- Debug kit `megalith-debug/`: netconsole, ftrace dump on oops,
  `ipi_storm.ko` (never reproduced the hang), `smp.panic_on_ipistall`. A 2 MB
  ftrace dump at 9600 baud wedged the box for over an hour, so the ring was cut
  to 128 KB. Netconsole does not work in panic context, so capture moved to the
  serial console logged by `screen`.
- Status: none of these fixed the hang. The IPI-loss model was disproved on
  2026-08-09 (section 4.5).

### 4.3 June 2026: firmware RE, capture tooling, maxcpus=1, WTINT

- 2026-06-12: hang reproduced under the git test loop (~4 h 46 min). CMM RE
  found the HALT watchdog (`srom_poll` at 0x03fb8980 in CMM3_V2_7_5): the CMM
  polls each EV7's status bit 0x10, pulses HALT, then prints "needs to be
  reset". This path writes no logout frame. `crashdump` (SM 0xB05) only ever
  returned the same HALT_CODE 0x1002 frame.
- 2026-06-14/15: 0x680 system-event injector (SM 0x416 -> CMM
  `srom_logout_rsp`) and a kernel `marvel_680_panic` hook, on the theory that
  0x680 is the only signal that reaches a CPU at IPL 7. `set
  ignore_cmm_resets on` at `MBM>` found by RE of `pmus_partcoord`: it keeps a
  wedged partition parked instead of auto-resetting, which every later live
  capture depended on.
- 2026-06-16: a theory write-up ranked page-table races, NXM double machine
  checks and miscompilation. SRM/PAL halt-code RE (later found to be on the VMS
  PAL, not the UNIX PAL). Network scandump attempts failed.
- 2026-06-16: **"hang reproduced at maxcpus=1"** (git loop, ~73 min), read as
  "single-CPU bug, SMP/IPI theory dead". See section 9: this contradicts the
  root cause and was never re-explained.
- 2026-06-17: "root cause: WTINT idle lost wakeup". `CONFIG_ALPHA_WTINT=n` and
  `idle=poll` runs survived (maxcpus=1). A PAL race in the WTINT path was
  analyzed and a 75-byte PAL patch built. Later retracted in three steps
  (section 4.6).
- 2026-06-17: scandump made to work: MBM firmware patch forwarding SM 0x0503
  plus a routing fix on the management host. First 49,180-byte `.sd` files. Dumps of a
  wedged CPU differed by ~30% between captures; no bit-to-register map exists.
- 2026-06-18/19: IPI path RE (`wripir` sets `RBOX_IREQ<19>`, acked by W1C).
  Removing `do_entInt`'s `local_irq_disable()` (commit 8413eb755) panics at
  bring-up: it is load-bearing.
- 2026-06-22: `tickwatch` (RPCC-based watcher of the boot CPU's tick),
  IPI-delivery breadcrumbs, shutdown-stall reporting. The es47 analysis split
  the problem into class A (shutdown/IPI hang, "probably fixed") and class B
  (total silence, open).
- 2026-06-29: **"resolved: faulty EV7 instance 1"**. Evidence: the
  `phase=29` breadcrumb (CPU1 finished a timer interrupt, then stopped
  retiring instructions), every logged fault on instance 1, and after
  physically removing that CPU module, 6/6 clean reboots and a ~69 h git soak.
- 2026-07-05: CPU module reinstalled; hang returned (EV7 0 flagged first).
  New suspect: the DUO board.

### 4.4 July to August 2026: hardware suspects

- Early August: CPU board replaced. 2026-08-11: hang back on the new board.
- 2026-08-12, tooling day:
  - HALT_CODE 0x1002 traced to CMM `env_gen_680` (synthetic environmental
    frame), not a PAL halt code; `crashdump` is blind to real frames.
  - Real frames come from the MBM VxWorks shell (port 322):
    `err_find_next_logout` + `cli_plogout`, later scripted.
  - CMM's on-flash SRM fetched (`e cmm0`, throttled): V7.3-11.
  - MBM patches 0006/0007 for EV7 CSR read/write; patch 0005 bricked the MBM
    until FSL recovery (rule: MBM patches must preserve size).
  - OCLA armed properly via `modify partition -hp Default_HP -ocla on`.
  - **Scandump against a running CPU crashed the machine.**
  - WTINT measured as a no-op (RPCC runs at full rate while "idle"); the WTINT
    PAL patch was flashed anyway and is inert.
  - Separate bug found: console interval timer is 991.82 Hz but
    `CONFIG_HZ=1024`, so the kernel clock runs 3.07% slow.
- 2026-08-13: OCLA soak rig. Five captured hangs with scandumps of both CPUs:
  95% of latches identical across failures, read as "deterministic,
  common-mode, Linux having no way to cause it". One hang left EV7 1 "Invalid"
  with memory halved to 4 GB. PS0 was unplugged; leading hypothesis became
  power.
- 2026-08-14: power supply A/B (n=5 each, Mann-Whitney U = 9, not
  significant): power retired. Sixteen-dump cross analysis: only block 0 of a
  hung chip reproducible; "there is no way to build the map".
- 2026-08-15: voltage monitoring RE: CPU rails have fail-low 0.000 V, so the
  firmware cannot declare a CPU undervoltage; no voltage events in 16 hangs.

### 4.5 August to September 2026: IPI loss disproved, fast reproducer, livelock

- 2026-08-09/10: `CONFIG_ALPHA_IPI_DOORBELL_PROBE` sampled `RBOX_INT<19>`
  whenever a software IPI was pending: zero lost IPIs in 1.07 M. EV7 IPIs are
  level-held, not edge-triggered; the RIF counter measured normal delivery
  latency. IPI-loss theory retracted.
- 2026-09-27: first full live capture with `ignore_cmm_resets` (OCLA,
  scandump, 30 logout frames). EXC_ADDR scattered, no dominant PC. 600 frames
  drained: every CPU1 frame has `RBOX_N_ERR`, every CPU0 frame `RBOX_S_ERR`.
  `maxcpus=1` under git load ran **5 h+ clean**. Evening breakthrough:
  `execstorm.sh` (fork/exec storm) wedged in minutes.
- 2026-09-28: `churn.c` modes and `churnseq.sh` (now [alpha-reap-churn](https://github.com/alphalinux/alpha-reap-churn)): **`clonenosig` wedges
  in seconds.** Survival table: anything that reaps children with `wait4` on
  both CPUs wedges; threads, context switches, faults, `waitn`, `pgid`,
  `times` and coherence ping-pong survive. Cold boots with all diagnostics
  passing still wedged.
- 2026-09-29: "megalith-capture SMP patches fix clonenosig" (300 s and 3600 s
  runs), falsified the same day: each patch alone wedges, and all four on clean
  mainline wedge. The tickwatch reproducer was SCHED_FIFO self-starvation.
  `CONFIG_ALPHA_SPINLOCK_LIVELOCK_DEBUG` (bounded RPCC wait, then panic) fired
  first try: `_raw_write_lock_irq+0x8c` on `tasklist_lock` from
  `release_task()`. Right site, wrong interpretation (LL/SC livelock).
- 2026-09-30 (branch `spinlock-livelock-debug`): ticket spinlocks, generic
  qrwlock, and backoff on every LL/SC loop (`backoff1` to `backoff17`). All
  wedged; `backoff16` wedged in ~1 s, which argued against the LL/SC
  forward-progress theory itself. Per-CPU markers "showed the stuck CPU making
  progress": a measurement error. x86_64 control (same test, 2 CPUs, 300 s)
  clean. Confirmed no logout frame per clonenosig wedge.

### 4.6 October to early November 2026: the PAL image mix-up, more ruled out

- 2026-10-25: all earlier WTINT, dispatch and machine-check entry analysis had
  been done on the **VMS PAL** at file offset 0, not the UNIX PAL at 0x10000
  that Linux runs. In the UNIX PAL, `call_pal 0x3e` (WTINT) is OPCDEC, which
  Linux patches to a no-op on first use. WTINT theory retracted for good. The
  SRM symbol table identified the common EXC_ADDR 0x2D5524 as
  `krn$_micro_delay+0xa4`, an interrupt landing site. The
  [Alphabox](https://github.com/artur/alphabox) emulator notes already recorded "the PAL sends 1<<22 / 1<<23 via RBOX_IREQ": the mechanism
  behind the root cause.
- 2026-11-05: a Linux-side machine check landed at `default_idle_call+0x74`
  right after `swpipl` (landing site). The UNIX PAL machine-check handler never
  decodes `RBOX_*_ERR`. HALT_CODE 0x1001 = machine check in console PHYS mode,
  0x1000 = under the OS.
- 2026-11-06/07: MBM replaced, hang persists. By then all RAM, all VRMs, the
  DUO board, both CPUs and the MBM had been replaced, and the hang reproduced
  on each PSU alone. wh64 ruled out (kernel with no wh64 still wedged; the
  firmware's one wh64 is not on a live path). SRM 7.2 vs 7.3 ruled out (PAL
  region byte-identical). Striping ruled out (new MBM came up non-striped).
  Old kernels: sarge 2.6.8 cannot load, etch 2.6.18 oopses in IO7 setup, **v2.6.32
  (2009) wedges** within about a second. Another owner's ES45 ran the test
  300 s clean. Public reproducer: [alpha-reap-churn](https://github.com/alphalinux/alpha-reap-churn).

### 4.7 2026-11-11: second ES47, Tru64 comparison

- Another user's ES47 (Linux 7.0) hung on `churnseq.sh 300 clonenosig` with the
  same CMM messages: a common-mode cause, not one bad board. Direction set:
  "this has to be either a Linux bug or a problem where Linux is missing a
  hardware workaround"; "Tru64 uses exactly the same firmware and PALcode";
  "They would not have sold systems with this problem under Tru64."
- Netboot image with busybox and churn built for other testers
  (`es47-churn-netboot`).
- Tru64 5.1B-4 `vmunix` and `genvmunix` imported into Ghidra, with a new
  `fixedgp` compiler spec in ghidra-alpha (`f026bd7`) for single-gp kernel
  images. Findings (recorded in that Ghidra project's notes, not published
  here): IO7 programming, interrupt routing, DMA windows,
  error vectors and throttling, logout frame layout and OCLA usage all match
  Linux. Two kernel-side EV7 differences: Tru64 writes `RBOX_IMASK`, and sets
  `RBOX_NSVC<20>` ("DWR") on every CPU. The complete list of EV7 CSR writes
  Tru64 makes was enumerated.
- Branch `marvel-csr-dump` (`/proc/marvel_csrs`): live `RBOX_IMASK` already a
  superset of Tru64's (IMASK theory dead); `NSVC<20>` clear. Firmware never
  sets it (XSROM composes NSVC at 0x5264-0x52ac).
- DWR tests: a late write wedged with a CPU1 machine check; an early write from
  the boot CPU froze during boot. With `maxcpus=1`, DWR on both nodes ran
  ~120 GB of cross-node traffic without error.
- `/proc/marvel_tru64` replayed Tru64's exact per-SOC sequence on each CPU in
  process context (clear errors, W1C `RBOX_INT`, set IMASK, set DWR): stable,
  but clonenosig still wedged within 5 s. **Configuration differences ruled
  out.**
- Theory "the inter-CPU link shuts down after an uncorrectable error"
  (logout frames with `RBOX_N_CFG = 0x3700`): retracted the same night, those
  frames were console-mode reset artifacts. `/proc/marvel_linkwatch` (100 ms
  poller of every RBOX error and config register) showed **no change at all
  before a freeze**.
- Fast freeze detection: a console-silence watcher on the console server plus
  a 1 s `/dev/kmsg` heartbeat cut detection to about 6 s.

### 4.8 2026-11-12: wedgewatch finds the PAL loop

- Tru64-style LL/SC layout (`tru64-llsc`, `f7f3506b7288`: 16-byte aligned
  `ldx_l`, backward retries): wedged ~8 s in. Ruled out.
- Key realization: Alpha `sched_clock` is jiffies-based, so all time-based
  detectors are blind once both CPUs are at IPL 7. Use RPCC-bounded waits and
  print straight to the SRM console.
- Branch `wedgewatch` (on `marvel-csr-dump`), with and without lockdep:
  - `d297901680af`: out-of-line spin/read/write lock slow paths and
    `csd_lock_wait` bounded by ~4 s of cycles, reporting via `srm_puts`. First
    capture: `WEDGE cpu0 #1 write fffffc0001fa80c0 (tasklist_lock) val
    fffffffe ipl 7 ... from _raw_write_lock_irq+0x60`. 0xfffffffe = exactly
    one reader.
  - `0c85ece45578`: per-CPU rwlock trails. CPU1's last event is a
    `tasklist_lock` read with no unlock; every earlier pair balances; CPU1's
    event count is frozen. CPU1 holds the read lock and has stopped.
  - `579b66c5de2b`: CPU0 scans CPU1's stack: `sys_wait4 -> do_wait ->
    wait_consider_task -> wait_task_zombie`, no interrupt frames.
  - `0251f6de533b`: quiet probe (CPU0 stops touching shared memory for 2 s):
    CPU1 still stuck. Not starvation.
  - Lockdep and `DEBUG_SPINLOCK` off: still wedges in ~20 s.
  - `7996ec734f6f`: breadcrumbs through the `wait4` walk. CPU1 stops at
    different stages each time; CPU0 can read every line CPU1 would load.
  - `0e400945ae2c`: CSR snapshot at the wedge: links up, RBOX error registers
    at baseline, **CPU1 `RBOX_INT = 0x8000` (INTT pending, not taken)**. A run
    with journald stopped, eth0 down and files on tmpfs still wedged: IO7 and
    DMA not required.
  - `f49bb9ce289b`: stop and read CPU1's OCLA from CPU0 at the wedge (Tru64's
    method; needs the partition OCLA attribute). CPU1 unit 1: **5 distinct
    words, period 6**.
  - `eb6c5712a511`: unstick sweep (CPU0 takes every relevant line exclusive):
    CPU1 does not resume. Coherence ruled out.
  - Reference captures with a test program pinned to CPU1: user loop 1895
    distinct words, `getpid` loop 1967, **`call_pal rduniq` loop 5 distinct,
    period 6, the same words as every wedge.** CPU1 is looping in PALcode.
- Static RE of the UNIX PAL interrupt path: vector 0x680, ISUM dispatch at
  0x4c80, EI dispatch at 0x6400, `swpipl`'s IER table at PAL_BASE+0xd00 (IPL 7
  = `0x2000000000`, EI4 only), timer handler at 0x66ec.

### 4.9 2026-11-12: reading CPU1's PAL state, root cause, proof

- **cserve 0x4f is an arbitrary physical read.** In the UNIX PAL (0xa3f4) it
  returns `hw_ldl/p` of `T + a2*592 + 4*idx`, with `T = base + *(base+440)`
  and `base = *(424(a5))`. `a2` is unchecked. Searching for the table found
  `T = 0x1e6fa0`, `base = 0` (the console area is at phys 0). NXM reads return
  all-ones without a machine check, so probing is safe. This removed the
  June conclusion that per-CPU PAL state is unreadable from Linux (which had
  been about the VMS PAL anyway). Commits `8fa0f6b49b4e`, `24b0ae39c562`.
- PAL copies located by IER signature (console PAL 0x30000, UNIX PAL 0x40000,
  and the node-1 copies at 0x4_0003_0000 and 0x4_0004_0000). PAL scratch
  (`a5`): CPU0 0x8000, **CPU1 0x4_0000_8000**, with the last exception PC at
  +96 and the tick counter at +480. Per-CPU logout areas from phys 0x1800:
  0x2000 and 0x4_0000_2000.
- `e3fda30d34c8`: dump CPU1's PAL scratch at the wedge. One second apart,
  **nothing changes; the tick counter is frozen.** CPU1 is not taking ticks or
  IPIs and makes no stores.
- Enumerating every store-free backward polling loop in the UNIX PAL gave one
  exact match: **0x6aec**, next to the timer handler's 128-tick branch.
  Tracing back from it gave the rendezvous on phys 0x140 (section 2).
- **Proof**, on one boot of the `wedgewatch` kernel: cleared 0x140 via `/dev/mem` (202,087
  samples all 0 afterwards), `churnseq.sh 300 clonenosig` completed for the
  first time ever. Set it back to 1: frozen about 30 s into the next run.

### 4.10 2026-11-12: fix and validation

- First fix on 7.4 (`ed560151cd23`): its first version stalled boot
  (section 2.5); the second added the `RBOX_IREQ<23>` release. It passed
  300 s and 1200 s of clonenosig the same day. Halt to SRM and a warm boot
  from the `P00>>>` prompt both work with the flag clear.
- Later the same kernel, with a timer doing the IO7 reads (9.2) and a
  tick-rate fix, passed 3 h of clonenosig after a warm boot and 3 h after a
  cold power-on.
- 2026-12-13: the reworked series (clear in `marvel_init_arch()`, IO7 reads
  from a kernel timer) was sent to linux-alpha. Results in section 1.

---

## 5. Ruled out, with the evidence

| Suspect | Evidence |
|---|---|
| Faulty CPU, DUO, RAM, VRMs, MBM | All replaced; hang persists. A second ES47 reproduces it. |
| Power supply | PS A/B, n=5 each, not significant; reproduces on each PSU alone. |
| CPU undervoltage | Firmware cannot report it (fail-low 0 V); no voltage events in 16 hangs. |
| Memory striping | New MBM came up non-striped; still wedged. |
| SRM 7.2 vs 7.3 | PAL region byte-identical. |
| wh64 | No-wh64 kernel wedged in ~15 s. |
| Recent Linux regression | v2.6.32 wedges. |
| Generic kernel bug | x86_64 and ES45 run the test clean. |
| Lost IPI | Doorbell probe: 0 losses in 1.07 M IPIs. |
| WTINT lost wakeup | WTINT is OPCDEC in the UNIX PAL; Linux patches it to a no-op. |
| LL/SC livelock, writer starvation, lock algorithm | Ticket locks, qrwlock and backoff everywhere all wedge; quiet probe: CPU1 stays stuck when CPU0 backs off. |
| Lock-order deadlock | Lockdep never fired. |
| Instruction layout of LL/SC sequences | Tru64-style layout wedges. |
| Missing Tru64 RBOX/IMASK/NSVC DWR setup | Exact per-SOC replay wedges in 5 s. |
| Inter-CPU link errors or shutdown | linkwatch: no RBOX change before the freeze; link-down frames were reset artifacts. |
| Coherence, stuck cache line, lost memory fill | CPU0 reads every relevant line; exclusive sweep does not unstick CPU1. |
| IO7, DMA, devices | No-I/O run wedged. |

---

## 6. Retractions and superseded conclusions

| Claim | When | Replaced by |
|---|---|---|
| The hang writes a logout frame, then asserts HALT | 05-31 | HALT watchdog RE, 06-12: no frame on this path |
| HALT_CODE 0x1002 = double error abort, then stale RAM | 05-31, 06-16 | CMM `env_gen_680` synthetic frame, 08-12 |
| Lost IPI edge (IPI_RESCHEDULE, CALL_FUNC) | May-June | Doorbell probe, 08-09/10 |
| Root cause: WTINT idle lost wakeup | 06-17 | No-op (08-12), OPCDEC in the UNIX PAL (10-25) |
| WTINT handler at 0xe1c0 / 0xe180 | 06-17 | Wrong PAL image |
| Live PAL state unreadable from Linux | June | cserve 0x4f physical read, 11-12 |
| Root cause: bad EV7 instance 1 | 06-29 | Hang returned on reinstall (07-05) and on a new board (08-11) |
| DUO board | 07-05 | DUO replaced, 11-07 |
| Scandump is safe on a running CPU | June | Crashed the machine, 08-12 |
| Power | 08-13 | PS A/B, 08-14 |
| "Deterministic common-mode state, Linux cannot cause it" (scan dumps) | 08-13 | Root cause is a Linux-visible deadlock with CPU1 in a PAL loop |
| clonenosig reproduces a hardware fault | 09-28 | No frames per wedge, 09-29/30 |
| `megalith-capture` patches fix clonenosig | 09-29 | Same-day clean-mainline test |
| tickwatch caught the real fault | 09-29 | SCHED_FIFO self-starvation |
| SRM "event dispatcher" crash site | 09-29 | Interrupt landing site in `krn$_micro_delay` |
| tasklist_lock LL/SC livelock or writer starvation | 09-29/30 | backoff16 wedge; 11-12 PAL loop |
| Link shut down after a double-bit error | 11-11 | Reset artifacts; linkwatch clean |
| Linux misses a Tru64 RBOX setting (IMASK, DWR) | 11-11 | Tru64 replay still wedges |
| CPU1 starved of memory by CPU0's spinning | 11-12 | Quiet probe |
| CPU1 lost a memory response | 11-12 | OCLA: PAL loop |

---

## 7. Tools and techniques worth keeping

- **Reproducer:** `churnseq.sh 300 clonenosig` from
  [alpha-reap-churn](https://github.com/alphalinux/alpha-reap-churn). Seconds instead of hours.
- **Freeze detection:** watch the captured serial console log for silence,
  plus a 1 s heartbeat to `/dev/kmsg`.
- **Keep a wedged box wedged:** `set ignore_cmm_resets on` at `MBM>`.
- **Power and reset:** `smctl part poweroff|poweron` from [marvel-sm-tools](https://github.com/alphalinux/marvel-sm-tools),
  or `power off`/`power on` at `MBM>`. Warm resets after a wedge often fail
  diagnostics; power off for about 2 minutes instead.
- **IRQs-off detection on Alpha:** bound waits with RPCC, report with
  `srm_puts`/`srm_printk`; jiffies-based detectors cannot work.
- **Cross-CPU inspection from the live CPU:** rwlock trails, stack scan,
  breadcrumbs, CSR snapshot (`wedgewatch` branch).
- **OCLA as a "what kind of loop" test:** stop and read the other CPU's OCLA
  from Linux, then compare distinct-word count and period against reference
  loops (user, syscall, `call_pal`). Requires `modify partition -hp
  Default_HP -ocla on` with the partition off.
- **Physical reads through PAL:** UNIX PAL cserve 0x4f with `T = 0x1e6fa0`
  reads any physical address, including the other node's PAL scratch.
- **Logout frames:** `err_find_next_logout` and `cli_plogout` through the MBM
  VxWorks shell on TCP port 322 (`ev7-logout-frames.md`); `crashdump` (SM 0x0B05)
  only shows the synthetic 0x1002 frame.
- **Which PAL:** Linux runs the UNIX PAL (file 0x10000 in
  `srmfw_v73-11_inflated.bin`), not the VMS PAL at file 0.

---

## 8. Code and artifacts

The fix is the linux-alpha series linked in section 1. The instrumentation
used to find the cause (`wedgewatch`: rwlock trails, stack scans,
breadcrumbs and CSR snapshots taken from the live CPU) and the CSR dump,
DWR and Tru64-replay experiments were never published.

Kernels tested along the way included a no-wh64 build, Debian sarge 2.6.8,
etch 2.6.18, 2.6.32, the CSR dump and DWR variants, `initcall_debug` and
`maxcpus=1` boots, `tru64-llsc`, and `wedgewatch` with and without lockdep.

Other repositories: a Tru64 Ghidra project (not published), ghidra-alpha
`f026bd7` (fixedgp cspec), [marvel-sm-tools](https://github.com/alphalinux/marvel-sm-tools) (the SM client),
[mbm-decompiler](https://github.com/alphalinux/mbm-decompiler) (the MBM and
CMM firmware analysis and patches), [alpha-reap-churn](https://github.com/alphalinux/alpha-reap-churn) (the
reproducer), and this repository.

---

## 9. What the cause does not explain

These are recorded so they are not mistaken for solved.

1. **The June `maxcpus=1` hangs.** On 2026-06-16 the git loop "wedged at
   maxcpus=1" (~73 min), on 06-17 a `maxcpus=1` boot reportedly wedged at idle,
   and on 06-29 one wedged during early boot. With one CPU in the OS there is
   nobody to park, so the rendezvous cannot cause these. Later `maxcpus=1` runs
   (5 h+, 09-27) were clean, and the 10-25 consolidation labeled the June result
   "pre-board-swap". Possibly a different fault on the old CPU board, a disk
   stall (a flaky `sda` was noted at the time), or the CMM reporting the idle
   secondary; none verified. A same-era note also says idle survived ~3 h,
   contradicting "wedged at idle within minutes".
2. **Machine-check frames** with `RBOX_N_ERR` (CPU1) and `RBOX_S_ERR` (CPU0),
   hundreds of them, many at SRM PCs; warm-reset diagnostic failures at the
   cross-EV7 tests after a wedge; POST stalls at "Loading SRM", CMM
   self-triggered power cycles, and intermittent CPU1 machine checks during
   aboot (many times on 2026-11-12). Some are side effects of resets and pulse
   resets (shown for the link-down frames), but this was never established for
   all of them.
3. **"EV7 1 went Invalid"** with memory halved (2026-08-13).
4. **EV7 0 flagged first** on 2026-07-05, 2026-09-27 and some other
   occasions. Under the cause, CPU1 is the stuck one.
5. **"Probing rescues a wedged box"** (June): explained at the time through
   WTINT wakeups, which do not exist. Never re-tested; probably from the
   `maxcpus=1`/old-board era.
6. **The 2026-09-29 `megalith-capture` survivals** (300 s and 3600 s on
   clonenosig) before the same patches failed on mainline. Possible by chance
   given a per-boot tick phase *(inference)*, but surprising.
7. **Why Tru64 does not hit the same deadlock.** Section 9.1 shows Tru64
   almost certainly runs with the flag set. The lock discipline argument in
   9.2 is an inference, not verified in Tru64 code.
8. **What the rendezvous is for**, and so what clearing it gives up. See 9.2.

### 9.1 What Tru64 does with phys 0x140 (static analysis, 2026-11-12)

- **Tru64 never touches the console area.** All of `vmunix` (1.9M
  instructions) was scanned with constant propagation that understands
  Tru64's `phys_to_kseg` idiom (`not 1; sll 0x29; or`), `lda`/`ldah`/`sll`/
  `or`/`addq` chains and calls to `phys_to_kseg()`. No load or store reaches
  KSEG phys 0x0-0x1fff, apart from one TGA2 false positive. The data has no
  `0xfffffc00000001xx` literal, and the only `0xfffffc0000000000` literals are
  not in the GP range. An earlier grep of the Marvel modules for 0x140 found
  only structure offsets.
- **Neither PAL writes the flag.** A scan of both PALs (VMS at file 0, UNIX at
  0x10000) for `HW_LD`/`HW_ST` with displacement 0x140 or 0x1a8 finds only
  reads of `base + 0x140` in the timer handlers. The other 0x140 stores use
  per-CPU save areas.
- **The VMS PAL has the same rendezvous** (0x9638-0x9690: the same
  `base + 0x140` test, primary ID compare and `RBOX_IREQ<23>` loop, plus an
  extra `blt t8` gate). So it is a console/PAL facility for every OS, not a
  Linux path.
- **Taken together, Tru64 runs with the flag set** whenever the console sets
  it, and its secondaries park every 128 ticks just as Linux's did *(inference:
  not observed under Tru64, since no Tru64 disk was available)*.
- **The primary does more than release the others.** See 9.2.
- **The console sets the flag in `show_version`** (code at 0x2df2e0, found
  after the fix). At 0x2df354-0x2df388 it computes
  `!!(vg_controllers || mc_controllers || datafire_found)` and stores it with
  `lda a3, 320(zero); stq a0, 0(a3)`. That is why searches for a store with
  displacement 0x140, or through a `base + 0x140` pointer, found nothing.
  - `vg_controllers` (0x271db4) counts VGA-class graphics controllers;
    `mc_controllers` (0x271d68) counts Memory Channel adapters;
    `datafire_found` (0x2810ac) is set for PCI IDs 114f:0021 and 114f:0022
    (Digi DataFire SYNC 2000).
  - On the test machine the trigger is the AGP Radeon 7500 (1002:5157).
    Removing it should leave the flag clear; not tested.
  - `show_version` runs once during power-on initialization, which matches
    the flag staying clear across halt and warm boot once the OS has cleared
    it.
  - Why graphics, Memory Channel or a DataFire card should call for the
    rendezvous is not known.
- Tru64 has a `POx_scratch` symbol, but it is a register-name table for
  error reports.

### 9.2 Exactly what the flag gates (PAL decode, 2026-11-12)

The whole UNIX PAL interval-timer handler (0x66ec-0x6bdc) was decoded, with
`hw_ld`/`hw_st` displacements and EV7/IO7 CSR addresses resolved against
`core_marvel.h`. The flag is tested only at 0x69f4. Everything below it is
the only thing that clearing the flag turns off:

1. **The secondary park** (0x6ab0-0x6af4), described in section 2.
2. **The primary's IO7 poke** (0x6a14 `bsr 0x6b10`). It runs before the
   primary sends the `RBOX_IREQ<23>` release, so it happens while
   secondaries whose 128th tick came first are still parked. The routine:
   - reads the 128-bit mask at `base + *(base + 0x138)`;
   - for each set bit (an EV7 PID), executes `mb`, then reads `POx_SCRATCH`
     (port CSR +0x600) on IO7 ports 0, 1, 2 and 3 of that PID, discarding
     the values;
   - finishes with `mb`.

   On the test machine that is four uncached CSR reads to the one IO7 (on PID 0)
   every 128 ticks, about 7.7 times a second.

**Correction to the SRM symbol table.** The old
`scripts/extract_srm_symbols.py` read the console's records as
`(name, value)` when they are `(value, name)`. So every name in
`srm_v73-11_symbols.tsv`, routines included, was attached to its neighbor's
address. Checked against code: under the right pairing `strlen` counts bytes
and `memset` replicates a byte. Under the old one, "strlen" was `strcpy`.
The script and the TSV are fixed. Names that changed in this document:
- 0x2D5524 is `krn$_micro_delay+0xa4`, not `krn$_readtime+0xa4`. It is still
  a console delay spin, so the landing-site conclusion stands.
- `node_halt_secondaries` is at 0x2a4010 and `node_halt_primary` at
  0x2a41f0.
- The IO7 discovery code below is in `memconfig`.

With the right pairing, the pointers in the console block say:

| Phys | Holds | Console variable |
|---|---|---|
| 0x130 | 0x271d04 | `cpu_mask` (the CPUs to release) |
| 0x138 | 0x280e58 | `galaxy_iop_mask` (the IO7s to poke) |
| 0x148 | 0x280e38 | `all_cpu_mask` |

**`galaxy_iop_mask` is the console's mask of EV7s that have an IO7
attached.** The console's IO7 discovery loop (`memconfig`, around
0x2f1534) does the
following for each PID:
- reads EV7 CSR 0xc000 (`IO_CFG`) and requires `(IO_CFG & 5) == 5`;
- sets the PID's bit in `galaxy_iop_mask`;
- writes the IO7's index to `PO7_SCRATCH` (0x300600).

Live `IO_CFG` agrees: pe0 0xc095 has an IO7 and pe1 0x81c0 does not. The
name comes from OpenVMS Galaxy, where it is the set of IOPs owned by this
instance, but it is filled the same way without Galaxy.

**IO7 work in the same handler that the flag does not gate** (it keeps
running after the fix). It is gated by the CPU's own `IO_CFG & 5` instead:
- *Every tick* (0x6788-0x68c4):
  - for IO7 ports 0-2, if bit 44 of `POx_RST[n]` (port 7 CSR
    0x300140/180/1c0) is set, write 32 to port CSR +0x41c0;
  - then read `IO_CFG` back.
- *Every 128th tick* (0x68e0-0x69f0), for each port 0-3 not held in reset
  (bit 44 of `POx_RST` clear):
  - write 0 to `POx_CTR56` (+0x5c0);
  - write a byte derived from the upper half of the tick-counter word to
    `POx_TIMER` (+0x80);
  - write 0xffffffff to `POx_CTR56` twice;
  - write the low nibble to `POx_TIMER`.

These look like the real IO7 maintenance: port timer reloads and a
port-reset recovery. They are untouched by the fix.

**The handler's tick divider.** When the field read from IPR 0x11 (bits
24-29) is zero, only every 4th hardware interval-timer interrupt reaches the
OS (0x6764-0x6784). The other three are dismissed after a 500-iteration
delay loop. This bears on the 991.82 Hz tick-rate finding.

**What the poke is for is still unknown** *(inference)*. That it is gated by
the same flag as graphics and Memory Channel detection (9.1) hints at an
I/O ordering or latency workaround, but nothing confirms it. A dummy read of a
scratch register changes no state. Its only effects are the following:
- it completes the primary's earlier posted writes to that IO7 (`mb` plus an
  uncached read);
- it shows the IO7 is reachable (a dead IO7 would machine-check the
  primary);
- it generates IO7 port traffic at a time when, in the intended design, the
  secondaries are quiet.

No erratum text names it in the console, the PAL or Tru64.

**How long a park normally lasts** *(inference from the decoded code, not
measured)*. A parked secondary does not count the ticks it misses. Its
interval-timer interrupt stays latched, so when it is released it takes
exactly one pending tick. From then on its counter is one ahead of the
primary's. Its next 128th tick therefore comes one tick before the
primary's, and it parks for about one tick.

That makes the scheme self-synchronizing:
- In steady state each secondary loses about 1 tick in 128, under 1% of its
  time, plus the primary's IO7 reads.
- A secondary that falls behind (lost ticks while its interrupts were off)
  W1C's the already-latched release, parks for one nearly full period
  (about 125 ms), and comes out one tick ahead again.
- A lagging primary costs the secondaries one longer park, then the same
  steady state resumes.

So the rendezvous looks like a PAL-level tick lock: it keeps every
secondary's tick count locked one tick ahead of the primary's, and gives
the primary a quiet moment for the IO7 reads. That would matter if the
CPUs' interval timers can drift apart. It would also matter to an OS that
expects per-CPU clock ticks to stay in step, as OpenVMS (whose Galaxy names
these masks) may. Under that reading, the hang needs a secondary to park,
for about 1 ms in every 128 ms, while holding a lock that the primary then
spins on with interrupts off. That fits a hang that takes tens of seconds
of heavy fork and reap to appear.
- **Why Tru64 survives** *(inference)*. A CPU parks only from its own timer
  interrupt, so it parks only while its IPL is below the clock. Tru64 follows
  the classic SMP rule: a spin lock is always taken at the highest IPL at
  which anyone acquires it. So a parked Tru64 CPU never holds a lock that
  another CPU spins on with the clock masked, and the primary keeps ticking
  and releases it. Linux breaks that rule on purpose for `tasklist_lock`:
  readers in `wait4()` take it with interrupts enabled, while writers spin in
  `write_lock_irq()` at IPL 7. Any other Linux wait that spins with IRQs off
  on a CPU that can be interrupted has the same exposure: an IRQs-off
  `stop_machine` rendezvous, or a spin lock taken with IRQs on by one holder
  and spun on with IRQs off by another. That is why the IRQs-off audit
  (section 10) is still worth doing even with the fix.
- **Cost of the fix.** Clearing 0x140 stops the park and the `POx_SCRATCH`
  reads in 9.2, and nothing else. The submitted fix keeps the reads: a
  kernel timer pinned to the console's primary CPU does the same reads per
  IO7 every HZ/8, which copies everything except the quiesce. The quiesce
  cannot be copied without stopping the other CPUs. Runs with the reads off
  were also clean, so nothing yet shows that they matter.

---

## 10. Open questions

- **Upstream review.** The series is on linux-alpha (v1 and v2, both
  2026-12-13). Points a reviewer may raise: other OS entry points (kexec), and
  whether the console expects the flag again after the OS halts (testing
  says not, for halt and warm boot).
- **Untested configurations:** a Marvel without a graphics card (the flag
  should never be set), a boot with CPU1 deassigned, and the second ES47.
- **Tru64.** Whether 0x140 reads 1 under real Tru64 (`kdbx` on `/dev/mem`)
  and whether its lock discipline is what keeps it safe (9.2).
- **What the `POx_SCRATCH` reads are for**, and why graphics, Memory Channel
  and DataFire hardware turn on the rendezvous (9.1, 9.2). An A/B soak with
  and without the reads could show whether anything depends on them.
- **Other IRQs-off waits on another CPU.** With the flag cleared these are no
  longer fatal on Marvel, but an IRQs-off cross-CPU wait was the amplifier
  here.
- **The other `megalith-capture` fixes.** `c8f5066129be` (deferred IRQ
  disable in `common_shutdown_1`) is worth sending anyway, since waiting for
  another CPU with IRQs off is fragile. `20c6f4183f2e` (shutdown barriers) and
  `cf5c569ce18d` (early gp) are independent fixes. The IPI "loss" patches
  (`c943d1b57165`, `5794f7adb492`, `cb6aabdfb268`) should be dropped.
- **Bugs found along the way:**
  - The tick rate: the console's 991.82 Hz against `HZ=1024` made the clock
    run 3.1% slow. A jiffies clocksource scaled to the HWRPB rate removed
    the clock steps over 6 h of testing. SMP Alpha can now use `rpcc` instead,
    through "alpha: Synchronize rpcc across CPUs on SMP" in the alpha tree.
  - An IPL 7 lockdep splat; the `kernel/smp.c:951` warning during the first
    fix attempt is the same issue.
  - The WTINT self-patch done with only a local `imb`, which can leave another
    CPU running the stale instruction. Addressed by "alpha: Do not oops on
    WTINT that another CPU has emulated" in the alpha tree.
- **The unexplained items** in section 9, especially the boot-time CPU1
  machine checks.
