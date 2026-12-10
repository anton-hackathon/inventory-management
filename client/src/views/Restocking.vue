<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="loadFailed" class="error">{{ error }}</div>
    <div v-else>
      <div class="card budget-card">
        <div class="budget-header">
          <label for="budget-slider" class="stat-label">{{ t('restocking.budgetSlider') }}</label>
          <span class="budget-value">{{ money(effectiveBudget) }}</span>
        </div>
        <input
          id="budget-slider"
          v-model.number="budget"
          class="budget-slider"
          type="range"
          min="0"
          :max="sliderMax"
          :step="BUDGET_STEP"
        />
        <div class="budget-scale">
          <span>{{ money(0) }}</span>
          <span>{{ money(maxBudget) }}</span>
        </div>
      </div>

      <div v-if="error" class="error">{{ error }}</div>

      <div v-if="orderResult" class="success-message" role="status">
        <span>
          {{ t('restocking.orderSuccess', {
            orderNumber: orderResult.order_number,
            date: formatDate(orderResult.expected_delivery)
          }) }}
        </span>
        <router-link to="/orders" class="success-link">{{ t('restocking.viewOrders') }}</router-link>
      </div>

      <div class="stats-grid">
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.budget') }}</div>
          <div class="stat-value">{{ money(recommendation ? recommendation.budget : budget) }}</div>
        </div>
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.totalCost') }}</div>
          <div class="stat-value">{{ money(recommendation ? recommendation.total_cost : 0) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remainingBudget') }}</div>
          <div class="stat-value">{{ money(recommendation ? recommendation.remaining_budget : 0) }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.itemCount') }}</div>
          <div class="stat-value">{{ items.length }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">
            {{ t('restocking.recommendedItems') }} ({{ items.length }})
            <span v-if="fetching" class="updating">{{ t('restocking.updating') }}</span>
          </h3>
          <button
            class="place-order-btn"
            type="button"
            :disabled="items.length === 0 || submitting || fetching || !!orderResult"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.placing') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="items.length === 0" class="empty-state">{{ t('restocking.noItems') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.name') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th class="num">{{ t('restocking.table.demand') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
                <th class="num">{{ t('restocking.table.quantity') }}</th>
                <th class="num">{{ t('restocking.table.lineTotal') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in items" :key="item.item_sku">
                <td><strong>{{ item.item_sku }}</strong></td>
                <td>{{ translateProductName(item.item_name) }}</td>
                <td>
                  <span :class="['badge', trendClass(item.trend)]">{{ trendLabel(item.trend) }}</span>
                </td>
                <td class="num">{{ item.current_demand.toLocaleString() }} / {{ item.forecasted_demand.toLocaleString() }}</td>
                <td class="num">{{ money(item.unit_cost, 2) }}</td>
                <td class="num">
                  {{ item.quantity.toLocaleString() }}
                  <span
                    v-if="isPartial(item)"
                    class="badge warning partial-badge"
                    :title="t('restocking.partialTitle', { forecast: item.forecasted_demand })"
                  >{{ t('restocking.partial') }}</span>
                </td>
                <td class="num"><strong>{{ money(item.line_total, 2) }}</strong></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrencyWithDecimals } from '../utils/currency'

const { t, currentCurrency, currentLocale, translateProductName } = useI18n()

const BUDGET_STEP = 1000
const DEBOUNCE_MS = 250
const DEFAULT_BUDGET = 10000

const loading = ref(true)
const fetching = ref(false)
const submitting = ref(false)
const error = ref(null)
// Only the initial load replaces the page with an error; refresh failures stay
// inline so the slider remains usable for a retry.
const loadFailed = ref(false)
const budget = ref(0)
const maxBudget = ref(0)
const recommendation = ref(null)
const orderResult = ref(null)

const items = computed(() => (recommendation.value ? recommendation.value.items : []))

// The range input only reaches multiples of the step from min, so round the slider
// max up to the next step; the real max_budget is applied by clamping when fetching.
const sliderMax = computed(() => Math.ceil(maxBudget.value / BUDGET_STEP) * BUDGET_STEP)
// What is actually requested and shown: the slider can overshoot max_budget by < one step.
const effectiveBudget = computed(() => Math.min(budget.value, maxBudget.value))

// Amounts from the API are in USD; formatCurrencyWithDecimals converts for JPY.
const money = (amount, decimals = 0) =>
  formatCurrencyWithDecimals(amount, currentCurrency.value, decimals)

const formatDate = (value) => {
  const date = new Date(value)
  if (isNaN(date.getTime())) return value
  return date.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric'
  })
}

// increasing=green, stable=blue, decreasing=red (classes defined globally in App.vue)
const trendClass = (trend) => (['increasing', 'stable', 'decreasing'].includes(trend) ? trend : 'stable')
const trendLabel = (trend) => (['increasing', 'stable', 'decreasing'].includes(trend) ? t(`trends.${trend}`) : trend)

// A quantity below the forecast means the budget ran out mid-item.
const isPartial = (item) => item.quantity < item.forecasted_demand

// Monotonic counter so a slow, older response can never overwrite a newer one.
let requestId = 0

const fetchRecommendations = async () => {
  const myId = ++requestId
  fetching.value = true
  try {
    const data = await api.getRestockRecommendations(effectiveBudget.value)
    if (myId !== requestId) return
    recommendation.value = data
    error.value = null
  } catch (err) {
    if (myId !== requestId) return
    // Drop the previous budget's plan so Place Order can't submit items
    // that don't match the budget the user just selected.
    recommendation.value = null
    error.value = t('restocking.loadError')
    console.error('Failed to load recommendations:', err)
  } finally {
    if (myId === requestId) fetching.value = false
  }
}

let debounceTimer = null
watch(budget, () => {
  // Any budget change invalidates the previous success message.
  orderResult.value = null
  // Mark as updating right away so Place Order can't submit items that no longer
  // match the slider while the debounce timer / request is pending.
  fetching.value = true
  clearTimeout(debounceTimer)
  debounceTimer = setTimeout(fetchRecommendations, DEBOUNCE_MS)
})

const placeOrder = async () => {
  if (items.value.length === 0 || submitting.value) return
  submitting.value = true
  error.value = null
  orderResult.value = null
  try {
    // Submit exactly what is displayed (button is disabled while a refresh is pending).
    const payload = items.value.map(i => ({ item_sku: i.item_sku, quantity: i.quantity }))
    orderResult.value = await api.createRestockOrder(payload)
  } catch (err) {
    error.value = t('restocking.orderError')
    console.error('Failed to place order:', err)
  } finally {
    submitting.value = false
  }
}

onMounted(async () => {
  try {
    // budget=0 call is only used to discover max_budget.
    const initial = await api.getRestockRecommendations(0)
    maxBudget.value = initial.max_budget
    recommendation.value = initial
    // Setting budget triggers the watcher, which fetches the default recommendation.
    budget.value = Math.min(DEFAULT_BUDGET, Math.floor(initial.max_budget / BUDGET_STEP) * BUDGET_STEP)
  } catch (err) {
    loadFailed.value = true
    error.value = t('restocking.loadError')
    console.error('Failed to load recommendations:', err)
  } finally {
    loading.value = false
  }
})

onBeforeUnmount(() => clearTimeout(debounceTimer))
</script>

<style scoped>
.budget-card {
  margin-bottom: 1.25rem;
}

.budget-header {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 0.75rem;
}

.budget-header .stat-label {
  margin-bottom: 0;
}

.budget-value {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
}

.budget-slider {
  width: 100%;
  accent-color: #2563eb;
}

.budget-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 0.25rem;
  font-size: 0.813rem;
  color: #64748b;
}

.success-message {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  background: #d1fae5;
  border: 1px solid #a7f3d0;
  color: #065f46;
  padding: 1rem;
  border-radius: 8px;
  margin-bottom: 1.25rem;
  font-size: 0.938rem;
}

.success-link {
  color: #065f46;
  font-weight: 600;
  text-decoration: underline;
  white-space: nowrap;
}

.updating {
  margin-left: 0.75rem;
  font-size: 0.813rem;
  font-weight: 400;
  color: #64748b;
}

.place-order-btn {
  background: #0f172a;
  color: #ffffff;
  border: none;
  border-radius: 6px;
  padding: 0.5rem 1.25rem;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.2s ease;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.partial-badge {
  margin-left: 0.5rem;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
  font-size: 0.938rem;
}
</style>
