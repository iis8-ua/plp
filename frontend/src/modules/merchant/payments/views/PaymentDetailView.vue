<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useBalanceStore } from '@/stores/balance.store'
import { usePaymentsStore } from '@/stores/payments.store'
import AppBreadcrumbs from '@/shared/components/layout/AppBreadcrumbs.vue'
import BalanceChips from '@/shared/components/data/BalanceChips.vue'
import Timeline from '@/shared/components/data/Timeline.vue'
import AppButton from '@/shared/components/ui/AppButton.vue'
import PageErrorState from '@/shared/components/ui/PageErrorState.vue'
import StatusBadge from '@/shared/components/ui/StatusBadge.vue'
import { formatCurrency, formatFullDateTime } from '@/shared/utils/format'

const route = useRoute()
const router = useRouter()
const payments = usePaymentsStore()
const balances = useBalanceStore()

const paymentId = computed(() => String(route.params.id ?? ''))
const payment = computed(() => payments.getById(paymentId.value))

const title = computed(() => {
  if (!payment.value) return ''
  if (payment.value.status === 'aceptado') return 'Pago correcto'
  if (payment.value.status === 'reembolsado') return 'Devolución completada'
  if (payment.value.status === 'pendiente') return 'Pendiente de confirmación'
  return payment.value.reason
})

const history = computed(() => [...(payment.value?.history ?? [])])

onMounted(async () => {
  await Promise.all([balances.load(), payments.load()])
})
</script>

<template>
  <div class="space-y-6">
    <BalanceChips />

    <div v-if="payments.loading && !payment" class="space-y-4">
      <div class="h-4 w-40 animate-pulse rounded bg-line-soft" />
      <div class="h-72 animate-pulse rounded-lg bg-line-soft" />
    </div>

    <PageErrorState
      v-else-if="!payment"
      title="Pago no encontrado"
      description="No hemos podido localizar este pago o ya no está disponible."
      action-label="Volver al listado"
      @action="router.push('/comercio/pagos')"
    />

    <template v-else>
      <div class="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <AppBreadcrumbs
          :items="[{ label: 'Pagos', to: '/comercio/pagos' }, { label: `Pago #${payment.id}` }]"
          separator=">"
        />
        <AppButton to="/comercio/pagos" variant="secondary" class="min-w-[212px]">
          Volver al listado
        </AppButton>
      </div>

      <div class="grid gap-6 xl:grid-cols-[minmax(0,1fr)_392px]">
        <section class="rounded-lg border border-line bg-white p-6">
          <StatusBadge kind="payment" :status="payment.status" size="md" />
          <h2 class="mt-3 text-[20px] font-semibold leading-[1.5] text-ink">{{ title }}</h2>
          <p
            v-if="payment.status === 'reembolsado'"
            class="mt-1 text-[12px] leading-[1.5] text-muted"
          >
            Devolución total de {{ formatCurrency(payment.amount, payment.currency) }}. El abono
            original está revertido.
          </p>

          <div class="mt-6 grid grid-cols-1 gap-x-8 gap-y-5 sm:grid-cols-2">
            <div>
              <p class="plp-micro">CLIENTE</p>
              <p class="mt-1 text-[14px] font-medium text-ink">{{ payment.client }}</p>
            </div>
            <div>
              <p class="plp-micro">CONCEPTO</p>
              <p class="mt-1 text-[14px] font-medium text-ink">{{ payment.concept }}</p>
            </div>
            <div>
              <p class="plp-micro">FECHA Y HORA</p>
              <p class="mt-1 text-[14px] font-medium text-ink">
                {{ formatFullDateTime(payment.createdAt) }}
              </p>
            </div>
            <div>
              <p class="plp-micro">N.º DE FACTURA DEL COMERCIO</p>
              <p class="mt-1 text-[14px] font-medium text-ink">{{ payment.invoice || '—' }}</p>
            </div>
          </div>

          <div class="mt-6 rounded-md bg-app p-4">
            <p class="text-[12px] leading-[1.5] text-muted">Importe total</p>
            <p class="mt-1 text-[20px] font-semibold leading-[1.5] text-ink">
              {{ formatCurrency(payment.amount, payment.currency) }}
            </p>
          </div>
        </section>

        <div class="space-y-6">
          <section class="rounded-lg border border-line bg-white p-6">
            <h2 class="text-[18px] font-semibold leading-[1.5] text-ink">Historial del pago</h2>
            <div class="mt-5">
              <Timeline :entries="history" show-seconds />
            </div>
          </section>
        </div>
      </div>

    </template>
  </div>
</template>
