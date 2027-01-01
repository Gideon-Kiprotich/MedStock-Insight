import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { InventoryPage } from '../pages/InventoryPage';
import { OrdersPage } from '../pages/OrdersPage';
import { api } from '../api/client';
import { useAuth } from '../context/AuthContext';
import { inputDate } from '../utils/date';
import type { PurchaseOrder, User } from '../types/api';

vi.mock('../api/client', () => ({
  api: {
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
    getInventoryBalances: vi.fn(),
    getInventoryTransactions: vi.fn(),
    createTransaction: vi.fn(),
    getPurchaseOrders: vi.fn(),
    getPurchaseOrder: vi.fn(),
    getOrderSuggestion: vi.fn(),
    getSupplierNames: vi.fn(),
    getSupplierPerformance: vi.fn(),
    createPurchaseOrder: vi.fn(),
    changePurchaseOrderExpectedDate: vi.fn(),
    receivePurchaseOrder: vi.fn(),
    cancelPurchaseOrder: vi.fn(),
    closeShortPurchaseOrder: vi.fn(),
  },
}));

vi.mock('../context/AuthContext', () => ({ useAuth: vi.fn() }));

const admin: User = {
  id: 'usr-admin',
  email: 'admin@test.example',
  full_name: 'Test Administrator',
  role: { id: 'r-1', code: 'ADMINISTRATOR', name: 'Administrator' },
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
};

const facilities = [
  { id: 'fac-1', code: 'F1', name: 'Test Facility', is_active: true, created_at: '' },
];

const medicines = [
  {
    id: 'med-1',
    code: 'M1',
    generic_name: 'Amoxicillin',
    strength: '500 mg',
    dosage_form: 'Capsule',
    unit_of_measure: 'capsules',
    is_active: true,
    created_at: '',
  },
];

const suggestion = {
  facility_id: 'fac-1',
  medicine_id: 'med-1',
  review_period_days: 14,
  lead_time_days: 5,
  planning_horizon_days: 19,
  forecast_run_id: 'run-1',
  forecast_days_available: 14,
  forecast_days_used: 14,
  used_average_daily_demand: true,
  average_daily_demand: 2.5,
  forecast_demand: 47.5,
  demand_over_planning_period: 47.5,
  safety_stock: 20,
  inventory_on_hand: 15,
  on_hand: 15,
  open_order_remaining: 5,
  incoming_transfers: 10,
  reserved_transfers: 4,
  suggested_quantity: 32,
};

const order: PurchaseOrder = {
  id: 'po-1',
  facility_id: 'fac-1',
  supplier_name: 'KEMSA',
  supplier_source_name: null,
  supplier_source_url: null,
  supplier_source_type: null,
  expected_delivery_date: '2027-02-10',
  status: 'CONFIRMED',
  reference_number: 'PO-AAA',
  order_date: '2027-01-01',
  closed_at: null,
  created_by: 'usr-manager',
  created_at: '2027-01-01T10:00:00Z',
  overdue: false,
  items: [
    {
      id: 'item-1',
      purchase_order_id: 'po-1',
      medicine_id: 'med-1',
      quantity_ordered: 10,
      quantity_received: 0,
      remaining_quantity: 10,
    },
  ],
  receipts: [],
};

const localToday = () => inputDate(new Date());
const localDay = (offset: number) => {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return inputDate(date);
};

beforeEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.mocked(useAuth).mockReturnValue({ user: admin } as never);
  vi.mocked(api.getFacilities).mockResolvedValue({
    data: facilities,
    pagination: { page: 1, page_size: 50, total: 1, total_pages: 1 },
  } as never);
  vi.mocked(api.getMedicines).mockResolvedValue({
    data: medicines,
    pagination: { page: 1, page_size: 200, total: 1, total_pages: 1 },
  } as never);
  vi.mocked(api.getInventoryBalances).mockResolvedValue({
    data: [],
    pagination: { page: 1, page_size: 200, total: 0, total_pages: 0 },
  } as never);
  vi.mocked(api.getInventoryTransactions).mockResolvedValue({
    data: [],
    pagination: { page: 1, page_size: 25, total: 0, total_pages: 0 },
  } as never);
  vi.mocked(api.createTransaction).mockResolvedValue({ id: 'tx-1' } as never);
  vi.mocked(api.getPurchaseOrders).mockResolvedValue({
    data: [order],
    pagination: { page: 1, page_size: 25, total: 1, total_pages: 1 },
  } as never);
  vi.mocked(api.getPurchaseOrder).mockResolvedValue(order);
  vi.mocked(api.getOrderSuggestion).mockResolvedValue(suggestion as never);
  vi.mocked(api.getSupplierNames).mockResolvedValue(['KEMSA']);
  vi.mocked(api.getSupplierPerformance).mockResolvedValue({
    data: [],
    pagination: { page: 1, page_size: 50, total: 0, total_pages: 1 },
  } as never);
  vi.mocked(api.receivePurchaseOrder).mockResolvedValue(order as never);
});

afterEach(() => cleanup());

async function openInventoryReceiptForm() {
  render(<InventoryPage />);
  await screen.findByRole('option', { name: 'Test Facility' });
  fireEvent.click(screen.getByRole('button', { name: /Record Inventory Transaction/i }));
  const form = screen.getByRole('form', { name: 'Record inventory transaction form' });
  await within(form).findByRole('option', { name: 'Test Facility (F1)' });
  fireEvent.change(within(form).getByLabelText('Facility'), { target: { value: 'fac-1' } });
  fireEvent.change(within(form).getByLabelText('Medicine'), { target: { value: 'med-1' } });
  fireEvent.change(within(form).getByLabelText('Quantity'), { target: { value: '5' } });
  return form;
}

describe('Manual receipt batch fields', () => {
  it('requires batch number and expiry date, rejects past dates, and sends valid local values', async () => {
    const form = await openInventoryReceiptForm();
    const batchInput = within(form).getByLabelText('Batch Number');
    const expiryInput = within(form).getByLabelText('Expiry Date');

    expect(batchInput).toBeRequired();
    expect(expiryInput).toBeRequired();
    expect(expiryInput).toHaveAttribute('min', localToday());

    fireEvent.change(batchInput, { target: { value: 'LOT-1' } });
    fireEvent.change(expiryInput, { target: { value: localDay(-1) } });
    fireEvent.click(within(form).getByRole('button', { name: 'Record Transaction' }));

    expect(await within(form).findByRole('alert')).toHaveTextContent(/past/i);
    expect(api.createTransaction).not.toHaveBeenCalled();

    const expiry = localDay(30);
    fireEvent.change(expiryInput, { target: { value: expiry } });
    fireEvent.click(within(form).getByRole('button', { name: 'Record Transaction' }));

    await waitFor(() =>
      expect(api.createTransaction).toHaveBeenCalledWith(
        expect.objectContaining({
          facility_id: 'fac-1',
          medicine_id: 'med-1',
          transaction_type: 'RECEIPT',
          quantity: 5,
          transaction_date: localToday(),
          batch_number: 'LOT-1',
          expiry_date: expiry,
        }),
      ),
    );
  });
});

describe('Purchase order receipt batch fields', () => {
  it('requires batch number and expiry date, rejects past dates, and sends them with the receipt', async () => {
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');
    fireEvent.click(screen.getByRole('button', { name: 'View order PO-AAA' }));
    await screen.findByRole('heading', { name: /Order PO-AAA/ });
    fireEvent.click(screen.getByRole('button', { name: 'Receive stock' }));

    const form = await screen.findByRole('form', { name: 'Receive stock form' });
    const batchInput = within(form).getByLabelText('Batch number');
    const expiryInput = within(form).getByLabelText('Expiry date');
    expect(batchInput).toBeRequired();
    expect(expiryInput).toBeRequired();
    expect(expiryInput).toHaveAttribute('min', localToday());

    fireEvent.change(batchInput, { target: { value: 'PO-LOT-1' } });
    fireEvent.change(expiryInput, { target: { value: localDay(-1) } });
    fireEvent.click(within(form).getByRole('button', { name: 'Record receipt' }));

    expect(await within(form).findByRole('alert')).toHaveTextContent(/past/i);
    expect(api.receivePurchaseOrder).not.toHaveBeenCalled();

    const expiry = localDay(45);
    fireEvent.change(expiryInput, { target: { value: expiry } });
    fireEvent.click(within(form).getByRole('button', { name: 'Record receipt' }));

    await waitFor(() =>
      expect(api.receivePurchaseOrder).toHaveBeenCalledWith(
        'po-1',
        expect.objectContaining({
          quantity: 10,
          received_date: localToday(),
          batch_number: 'PO-LOT-1',
          expiry_date: expiry,
        }),
      ),
    );
  });
});
