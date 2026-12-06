export type AdminRole = 'SUPER_ADMIN' | 'PAYMENT_ADMIN' | 'AUDITOR'
export type PaymentStatus =
  | 'CREATED'
  | 'AWAITING_PAYMENT'
  | 'DETECTED'
  | 'CONFIRMING'
  | 'PAID'
  | 'UNDERPAID'
  | 'OVERPAID'
  | 'EXPIRED'
  | 'FAILED'
  | 'MANUAL_REVIEW'
  | 'REFUNDED'

export interface AdminSessionRequest {
  dev_token: string
}

export interface AdminSessionResponse {
  authenticated: boolean
  role: AdminRole
  environment: 'development'
}

export interface HealthResponse {
  status: 'ok'
  mode: 'mock-development'
}

export interface MockConfiguration {
  network_id: 'ZNQ-MOCKNET-1'
  asset_id: 'ZNQ-MOCK-USD6'
  asset_decimals: 6
  usd_rate: '1'
  invoice_expiry_seconds: 1800
}

export interface ProductInvoiceRequest {
  project_id: string
  external_order_id: string
  user_id?: string
  product_id: string
  asset_id: 'ZNQ-MOCK-USD6'
  network_id: 'ZNQ-MOCKNET-1'
}

export interface DonationInvoiceRequest {
  project_id: string
  amount_usd: string
  asset_id: 'ZNQ-MOCK-USD6'
  network_id: 'ZNQ-MOCKNET-1'
  anonymous: boolean
  donor_name?: string
  message?: string
}

// Contracts are types only in this increment; invoice/payment endpoints are intentionally absent.
