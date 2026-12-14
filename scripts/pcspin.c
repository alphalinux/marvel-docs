/*
 * Spin at a known address with interrupts off, so an OCLA trace taken while
 * this runs has a PC to correlate against.
 *
 * This is also a rehearsal of the hardlock capture: the spinning CPU cannot
 * stop its own OCLA, so the freeze has to come from the other CPU, exactly as
 * it would when CPU0 is genuinely wedged.
 */
#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/delay.h>
#include <linux/smp.h>
#include <asm/timex.h>
#include <asm/hwrpb.h>
#include <linux/mm.h>
#include <linux/vmalloc.h>

static int ms = 15000;
module_param(ms, int, 0444);

static noinline void spin_here(unsigned long iters)
{
	volatile unsigned long i;

	/* Iteration count rather than get_cycles(): RPCC is 32 bits on Alpha,
	   so a cycle-difference loop wraps and falls straight through.  Tight,
	   self-contained, and interrupts are off, so the only instruction
	   stream on this CPU for the whole window is these few lines. */
	for (i = 0; i < iters; i++)
		barrier();
}

static int __init pcspin_init(void)
{
	unsigned long flags, cyc;

	{
		/* Module text is in vmalloc space, not KSEG, so the physical
		   address needs a page table walk rather than a fixed offset.
		   Without the real PA there is nothing to correlate an OCLA
		   trace against. */
		unsigned long va = (unsigned long)spin_here;
		unsigned long pa = ((unsigned long)vmalloc_to_pfn(spin_here) << PAGE_SHIFT)
				 | (va & ~PAGE_MASK);

		pr_info("pcspin: spin_here va 0x%lx pa 0x%lx (cpu %d)\n",
			va, pa, smp_processor_id());
		pr_info("pcspin: pa>>2 0x%lx  pa>>3 0x%lx  pa>>6 0x%lx\n",
			pa >> 2, pa >> 3, pa >> 6);
	}
	pr_info("pcspin: spinning %d ms with interrupts off\n", ms);

	cyc = (unsigned long)ms * 250000UL;

	local_irq_save(flags);
	spin_here(cyc);
	local_irq_restore(flags);

	pr_info("pcspin: done\n");
	return 0;
}

static void __exit pcspin_exit(void) { }
module_init(pcspin_init);
module_exit(pcspin_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("spin at a known PC for OCLA correlation");
