// Read/arm the EV7 OCLA from the running CPU, using the same CSR window the
// kernel already uses for RBOX (core_marvel.h EV7_CSR_KERN).
//
// The point: the CMM's mailbox path can only touch a CPU that has just been
// pulse-reset, and any route from there back to a running OS clears the OCLA.
// Arming therefore has to be done by the CPU itself while the OS is up.
#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/vmalloc.h>
#include <asm/io.h>

/* asm/io.h pulls in asm/core_marvel.h on a Marvel build, which is where
   EV7_CSR_KERN and friends live. */

#define OCLA0_CTL	0x26020UL
#define OCLA0_MISC	0x26030UL
#define OCLA1_CTL	0x24020UL
#define RBOX_WHAMI_OFF	0x30UL

#define OCLA_ENABLE	(1UL << 63)
#define OCLA_RUN	(1UL << 62)

#define OCLA0_TRACE	0x26120UL
#define OCLA1_TRACE	0x24120UL
#define TRACE_WORDS	16384

static int pe;
static int arm;
static int stop;
static int dump;
static int trace;		/* 1 = read OCLA0 trace, 2 = OCLA1 */
static int unit;		/* which OCLA stop=/arm= act on */
static int proctrig;		/* expose /proc/ocla_stop for a low-footprint freeze */
static ulong wraddr;		/* generic CSR poke, for probing mode bits */
static ulong wrval;
static unsigned long *tracebuf;
static int tracelen;
module_param(pe, int, 0444);
module_param(arm, int, 0444);
module_param(stop, int, 0444);
module_param(dump, int, 0444);
module_param(trace, int, 0444);
module_param(unit, int, 0444);
module_param(proctrig, int, 0444);
module_param(wraddr, ulong, 0444);
module_param(wrval, ulong, 0444);

/*
 * Read the trace out through the CSR window instead of the CMM mailbox.
 *
 * srom_ocladump goes through smlan_ev7_read, which only answers while the
 * target is sitting in SROM just after a pulse reset, and that reset is
 * exactly what floods the buffer.  But the trace port is an ordinary EV7 CSR,
 * and EV7 CSR space is globally addressable, so a running CPU can read the
 * buffer of any EV7 with no reset, no mailbox, and no service-processor
 * involvement at all.  Each read of the data port returns the next entry,
 * so a full pass is 16384 reads at one fixed address.  Reads of a frozen
 * buffer are not destructive: a second pass returns the same sequence.  We
 * still slurp one pass into a buffer so that seq_file restarts and partial
 * reads do not leave the port mid-sequence.
 */
static int ocla_trace_show(struct seq_file *m, void *v)
{
	int i;

	for (i = 0; i < tracelen; i++) {
		if (tracelen == 2 * TRACE_WORDS && i % TRACE_WORDS == 0)
			seq_printf(m, "# PE%d\n", i / TRACE_WORDS);
		seq_printf(m, "%6d 0x%016lx\n", i % TRACE_WORDS, tracebuf[i]);
	}
	return 0;
}

static int ocla_trace_open(struct inode *inode, struct file *file)
{
	return single_open(file, ocla_trace_show, NULL);
}

static unsigned long rd(unsigned long off);
static void wr(unsigned long off, unsigned long q);

static unsigned long rd_pe(int p, unsigned long off)
{
	volatile unsigned long *c = EV7_CSR_KERN(p, off);
	unsigned long q;

	mb();
	q = *c;
	mb();
	return q;
}

static void wr_pe(int p, unsigned long off, unsigned long q)
{
	volatile unsigned long *c = EV7_CSR_KERN(p, off);

	mb();
	*c = q;
	mb();
}

/*
 * Freeze via a pre-warmed one-line write instead of insmod.
 *
 * The buffer only holds the last ~16384 bus events, which is microseconds, so
 * whatever performs the freeze ends up recorded in it.  Doing the freeze with
 * "insmod ocla.ko stop=1" means module load, relocation, allocation and printk
 * all land in the window and push out everything we wanted to see, which is
 * why captures used to cluster by when they were taken rather than by what the
 * target CPU was doing.  Loading the module up front and freezing with a single
 * store from an already-resident path keeps that footprint small enough that
 * real history survives.
 */
static ssize_t ocla_stop_write(struct file *file, const char __user *buf,
			       size_t len, loff_t *off)
{
	unsigned long ctlreg = unit ? OCLA1_CTL : OCLA0_CTL;
	unsigned long port = unit ? OCLA1_TRACE : OCLA0_TRACE;
	unsigned long flags, ctl[2];
	int p, i;

	if (!tracebuf)
		return -ENOMEM;

	/* Freeze BOTH EV7s before reading either.  Which CPU wedges is exactly
	   what we do not know in advance, and the freeze must happen while the
	   window still holds the wedge: reading takes long enough that doing
	   it between the two stops would lose the second one. */
	local_irq_save(flags);
	for (p = 0; p < 2; p++) {
		ctl[p] = rd_pe(p, ctlreg);
		wr_pe(p, ctlreg, (ctl[p] & ~OCLA_RUN) | OCLA_ENABLE);
	}
	local_irq_restore(flags);

	for (p = 0; p < 2; p++)
		for (i = 0; i < TRACE_WORDS; i++)
			tracebuf[p * TRACE_WORDS + i] = rd_pe(p, port);
	tracelen = 2 * TRACE_WORDS;

	for (p = 0; p < 2; p++)
		pr_info("ocla: stop via proc: pe%d CTL 0x%016lx -> 0x%016lx\n",
			p, ctl[p], rd_pe(p, ctlreg));
	return len;
}

static const struct proc_ops ocla_stop_ops = {
	.proc_write	= ocla_stop_write,
};

static const struct proc_ops ocla_trace_ops = {
	.proc_open	= ocla_trace_open,
	.proc_read	= seq_read,
	.proc_lseek	= seq_lseek,
	.proc_release	= single_release,
};

static unsigned long rd(unsigned long off)
{
	volatile unsigned long *c = EV7_CSR_KERN(pe, off);
	unsigned long q;

	mb();
	q = *c;
	mb();
	return q;
}

static void wr(unsigned long off, unsigned long q)
{
	volatile unsigned long *c = EV7_CSR_KERN(pe, off);

	mb();
	*c = q;
	mb();
}

static int __init ocla_init(void)
{
	unsigned long whami, ctl;

	pr_info("ocla: pe=%d csr window %px\n", pe, EV7_CSR_KERN(pe, 0));

	whami = rd(RBOX_WHAMI_OFF);
	pr_info("ocla: RBOX_WHAMI = 0x%016lx (expect this cpu's id)\n", whami);

	ctl = rd(OCLA0_CTL);
	pr_info("ocla: OCLA0_CTL  = 0x%016lx  enable=%d run=%d\n",
		ctl, !!(ctl & OCLA_ENABLE), !!(ctl & OCLA_RUN));
	pr_info("ocla: OCLA0_MISC = 0x%016lx\n", rd(OCLA0_MISC));
	pr_info("ocla: OCLA1_CTL  = 0x%016lx\n", rd(OCLA1_CTL));

	if (dump) {
		/* Walk the two OCLA CSR blocks.  The CMM mailbox can only do this
		   in the brief window after a pulse reset, but a running CPU can
		   read another EV7's CSRs whenever it likes.  Of particular
		   interest is OCLA1_PC_CTL at 0x24240, which srom_ocladump dumps
		   by name and which implies OCLA1 can capture PCs; the fixed
		   mode the XSROM programs gives us Cbox events with no addresses,
		   which is not enough to locate a wedged CPU. */
		unsigned long base, off;

		for (base = 0x24000; base <= 0x26000; base += 0x2000) {
			for (off = 0; off < 0x300; off += 0x10) {
				unsigned long a = base + off, v;

				if (a == 0x24120 || a == 0x26120)
					continue;	/* data port: a read steps the sequence */
				v = rd(a);
				if (v)
					pr_info("ocla: csr 0x%05lx = 0x%016lx%s\n",
						a, v,
						a == 0x24240 ? "  <- OCLA1_PC_CTL" : "");
			}
		}
	}

	if (stop) {
		unsigned long ctlreg = unit ? OCLA1_CTL : OCLA0_CTL;

		/* This is the whole point of the module.  srom_ocladump stops an
		   OCLA with "ctl & ~RUN | ENABLE" (a CSR write, not a reset)
		   and warns loudly if it finds one still running at dump time,
		   because a running OCLA keeps overwriting the buffer while it is
		   being read.  The CMM cannot do that write on a wedged CPU: its
		   mailbox needs SROM, which needs the reset we are trying to
		   avoid.  A *different* EV7 can, because CSR space is globally
		   addressable, which is what pe= selects.  So: freeze the target's
		   trace from here first, and only then let anything reset it. */
		unsigned long new;

		ctl = rd(ctlreg);
		new = (ctl & ~OCLA_RUN) | OCLA_ENABLE;

		pr_info("ocla: stopping pe=%d OCLA%d (0x%05lx): writing 0x%016lx\n",
			pe, unit, ctlreg, new);
		wr(ctlreg, new);
		ctl = rd(ctlreg);
		pr_info("ocla: after stop = 0x%016lx  enable=%d run=%d -> %s\n",
			ctl, !!(ctl & OCLA_ENABLE), !!(ctl & OCLA_RUN),
			(ctl & OCLA_RUN) ? "STILL RUNNING" : "frozen");
	}

	if (wraddr) {
		/* OCLA0_CTL and OCLA1_CTL differ in exactly bits 54 and 41
		   (0xc0402300 vs 0xc0002100 in the upper word), so those most
		   likely select what the unit traces.  Neither unit encodes a PC
		   in the mode the XSROM programs, so the mode bits and
		   OCLA1_PC_CTL are what is left to try. */
		unsigned long before = rd(wraddr);

		wr(wraddr, wrval);
		pr_info("ocla: csr 0x%05lx: 0x%016lx -> wrote 0x%016lx -> reads 0x%016lx\n",
			wraddr, before, wrval, rd(wraddr));
	}

	if (proctrig) {
		tracebuf = vmalloc(2 * TRACE_WORDS * sizeof(*tracebuf));
		if (!tracebuf)
			return -ENOMEM;
		proc_create("ocla_trace", 0444, NULL, &ocla_trace_ops);
		proc_create("ocla_stop", 0222, NULL, &ocla_stop_ops);
		pr_info("ocla: armed pe=%d unit=%d; echo 1 > /proc/ocla_stop to freeze\n",
			pe, unit);
	}

	if (trace) {
		unsigned long port = trace == 2 ? OCLA1_TRACE : OCLA0_TRACE;
		int i;

		tracebuf = vmalloc(TRACE_WORDS * sizeof(*tracebuf));
		if (!tracebuf)
			return -ENOMEM;
		for (i = 0; i < TRACE_WORDS; i++)
			tracebuf[i] = rd(port);
		tracelen = TRACE_WORDS;
		proc_create("ocla_trace", 0444, NULL, &ocla_trace_ops);
		pr_info("ocla: read %d words from OCLA%d trace port 0x%05lx -> /proc/ocla_trace\n",
			tracelen, trace - 1, port);
	}

	if (arm) {
		/* Re-arm without a reboot.  Firmware only arms the OCLA during the
		   XSROM load, so without this every capture costs a partition
		   reset, and for a hang workflow you want to re-arm in place.
		   Setting RUN from the running core reset the machine once, so
		   arm=2 has to be asked for explicitly. */
		unsigned long ctlreg = unit ? OCLA1_CTL : OCLA0_CTL;
		unsigned long new;

		ctl = rd(ctlreg);
		new = arm >= 2 ? (ctl | OCLA_ENABLE | OCLA_RUN)
			       : ((ctl & ~OCLA_RUN) | OCLA_ENABLE);

		pr_info("ocla: arming OCLA%d (0x%05lx): writing 0x%016lx (arm=%d)\n",
			unit, ctlreg, new, arm);
		wr(ctlreg, new);
		ctl = rd(ctlreg);
		pr_info("ocla: after arm  = 0x%016lx  enable=%d run=%d -> %s\n",
			ctl, !!(ctl & OCLA_ENABLE), !!(ctl & OCLA_RUN),
			(ctl & OCLA_ENABLE) ? "ENABLED" : "did not stick");
	}
	return 0;
}

static void __exit ocla_exit(void)
{
	if (proctrig)
		remove_proc_entry("ocla_stop", NULL);
	if (tracebuf) {
		remove_proc_entry("ocla_trace", NULL);
		vfree(tracebuf);
	}
}
module_init(ocla_init);
module_exit(ocla_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("read/arm the EV7 OCLA from the running CPU");
