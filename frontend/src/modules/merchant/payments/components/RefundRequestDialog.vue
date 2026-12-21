<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import AppButton from '@/shared/components/ui/AppButton.vue'
import AppInput from '@/shared/components/ui/AppInput.vue'
import AppModal from '@/shared/components/ui/AppModal.vue'
import AppTextarea from '@/shared/components/ui/AppTextarea.vue'
import { formatCurrency, formatFullDateTime } from '@/shared/utils/format'
import type { Payment } from '@/types'

const props = withDefaults(
  defineProps<{
    open: boolean
    payment: Payment | null
    loading?: boolean
  }>(),
  { loading: false },
)

const emit = defineEmits<{
  confirm: [payload: { reason: string; amount: number }]
  cancel: []
}>()

const reason = ref('')
const amountInput = ref('')
const error = ref('')

const maxAmount = computed(() => props.payment?.remainingAmount ?? 0)

const parsedAmount = computed(() => {
  const normalized = amountInput.value.trim().replace(',', '.')
  return normalized === '' ? Number.NaN : Number(normalized)
})

const remainingAfter = computed(() => {
  if (!Number.isFinite(parsedAmount.value)) return maxAmount.value
  return Math.max(0, maxAmount.value - parsedAmount.value)
})

watch(
  () => props.open,
  (open) => {
    if (open && props.payment) {
      reason.value = ''
      amountInput.value = props.payment.remainingAmount.toFixed(2)
      error.value = ''
    }
  },
)

function submit(): void {
  if (!props.payment) return
  const raw = amountInput.value.trim().replace(',', '.')
  const value = parsedAmount.value

  if (!Number.isFinite(value) || value <= 0) {
    error.value = 'Introduce un importe válido mayor que 0.'
    return
  }
  if (!/^\d+(\.\d{1,2})?$/.test(raw)) {
    error.value = 'Usa como máximo dos decimales.'
    return
  }
  if (value > maxAmount.value) {
    error.value = `El importe máximo es ${formatCurrency(maxAmount.value, props.payment.currency)}.`
    return
  }

  error.value = ''
  emit('confirm', { reason: reason.value.trim(), amount: Math.round(value * 100) / 100 })
}
</script>

<template>
  <AppModal
    :open="open"
    size="lg"
    hide-header
    :close-on-overlay="!loading"
    @close="emit('cancel')"
  >
    <template v-if="payment">
      <h2 class="text-[24px] font-semibold leading-[1.5] text-ink">Solicitar devolución</h2>
      <p class="mt-1 text-[14px] leading-[1.5] text-muted">
        Revisa los datos del pago antes de solicitar la devolución.
      </p>

      <div class="mt-6 rounded-lg border border-line p-5">
        <div class="grid grid-cols-1 gap-x-8 gap-y-4 sm:grid-cols-2">
          <div>
            <p class="text-[12px] leading-[1.5] text-muted">Cliente</p>
            <p class="mt-0.5 text-[14px] font-medium leading-[1.5] text-ink">{{ payment.client }}</p>
          </div>
          <div>
            <p class="text-[12px] leading-[1.5] text-muted">Concepto</p>
            <p class="mt-0.5 text-[14px] font-medium leading-[1.5] text-ink">{{ payment.concept }}</p>
          </div>
          <div>
            <p class="text-[12px] leading-[1.5] text-muted">Fecha</p>
            <p class="mt-0.5 text-[14px] font-medium leading-[1.5] text-ink">
              {{ formatFullDateTime(payment.createdAt) }}
            </p>
          </div>
          <div>
            <p class="text-[12px] leading-[1.5] text-muted">Factura</p>
            <p class="mt-0.5 text-[14px] font-medium leading-[1.5] text-ink">{{ payment.invoice }}</p>
          </div>
        </div>
      </div>

      <div class="mt-4 rounded-lg bg-app px-5 py-4">
        <div class="flex items-start justify-between gap-4">
          <div>
            <p class="text-[12px] leading-[1.5] text-muted">Importe total</p>
            <p class="mt-1 text-[28px] font-semibold leading-[1.2] text-ink">
              {{ formatCurrency(payment.amount, payment.currency) }}
            </p>
          </div>
          <div class="text-right">
            <p class="text-[12px] leading-[1.5] text-muted">Restante devolvible</p>
            <p class="mt-1 text-[20px] font-semibold leading-[1.2] text-ink">
              {{ formatCurrency(payment.remainingAmount, payment.currency) }}
            </p>
          </div>
        </div>
        <p class="mt-2 text-[12px] leading-[1.5] text-muted">
          Puedes solicitar una devolución total o parcial. El resto del pago seguirá disponible
          para futuras devoluciones.
        </p>
      </div>

      <div class="mt-4">
        <AppInput
          v-model="amountInput"
          type="number"
          inputmode="decimal"
          label="Importe a devolver"
          :suffix="payment.currency"
          :error="error"
          :hint="`Importe máximo: ${formatCurrency(maxAmount, payment.currency)}`"
        />
        <p class="mt-1 text-[12px] leading-[1.5] text-muted">
          Restante tras esta devolución:
          <span class="font-medium text-ink">
            {{ formatCurrency(remainingAfter, payment.currency) }}
          </span>
        </p>
      </div>

      <div class="mt-6">
        <AppTextarea
          v-model="reason"
          label="Motivo (opcional)"
          placeholder="Describe el motivo de la devolución"
          :rows="3"
        />
      </div>

      <div class="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-[200px_minmax(0,1fr)]">
        <AppButton variant="secondary" :disabled="loading" @click="emit('cancel')">
          Cancelar
        </AppButton>
        <AppButton :loading="loading" @click="submit">
          Solicitar devolución
        </AppButton>
      </div>
    </template>
  </AppModal>
</template>
