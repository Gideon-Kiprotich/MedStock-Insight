import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { OrdersPage } from '../pages/OrdersPage';
import { StockoutRiskPage } from '../pages/StockoutRiskPage';
import { api } from '../api/client';
import { useAuth } from '../context/AuthContext';
import { inputDate } from '../utils/date';
import type { PurchaseOrder, User } from '../types/api';

vi.mock('../api/client', () => ({
  api: {
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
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
    getRiskAssessments: vi.fn(),
    getRiskExplanation: vi.fn(),
    getSettings: vi.fn(),
    getLatestRefreshJob: vi.fn(),
  },
}));

vi.mock('../context/AuthContext', () => ({
  useAuth: vi.fn(),
}));

const baseUser = {
  id: 'usr-base',
  email: 'user@test.example',
  full_name: 'Test User',
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
};

const manager: User = {
  ...baseUser,
  id: 'usr-manager',
  role: { id: 'r-2', code: 'SUPPLY_CHAIN_MANAGER', name: 'Supply Chain Manager' },
};

const admin: User = {
  ...baseUser,
  id: 'usr-admin',
  role: { id: 'r-1', code: 'ADMINISTRATOR', name: 'Administrator' },
};

const officer: User = {
  ...baseUser,
  id: 'usr-officer',
  facility_id: 'fac-1',
  role: { id: 'r-3', code: 'INVENTORY_OFFICER', name: 'Inventory Officer' },
};

const facilities = [
  { id: 'fac-1', code: 'F1', name: 'Own Facility', is_active: true, created_at: '' },
  { id: 'fac-2', code: 'F2', name: 'Other Facility', is_active: true, created_at: '' },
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

function makeOrder(overrides: Partial<PurchaseOrder> = {}): PurchaseOrder {
  return {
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
    ...overrides,
  };
}

function pageResponse<T>(data: T[], overrides: Record<string, unknown> = {}) {
  return {
    data,
    pagination: {
      page: 1,
      page_size: 25,
      total: data.length,
      total_pages: 1,
      ...overrides,
    },
  } as never;
}

function setUser(user: User) {
  vi.mocked(useAuth).mockReturnValue({ user } as never);
}

beforeEach(() => {
  vi.resetAllMocks();
  setUser(manager);
  vi.mocked(api.getFacilities).mockResolvedValue(pageResponse(facilities));
  vi.mocked(api.getMedicines).mockResolvedValue(pageResponse(medicines));
  vi.mocked(api.getPurchaseOrders).mockResolvedValue(pageResponse([makeOrder()]));
  vi.mocked(api.getPurchaseOrder).mockResolvedValue(makeOrder());
  vi.mocked(api.getOrderSuggestion).mockResolvedValue(suggestion as never);
  vi.mocked(api.getSupplierNames).mockResolvedValue(['KEMSA', 'Mission for Essential Drugs']);
  vi.mocked(api.getSupplierPerformance).mockResolvedValue(pageResponse([]));
  vi.mocked(api.createPurchaseOrder).mockResolvedValue(makeOrder() as never);
  vi.mocked(api.changePurchaseOrderExpectedDate).mockResolvedValue(makeOrder() as never);
  vi.mocked(api.receivePurchaseOrder).mockResolvedValue(makeOrder() as never);
  vi.mocked(api.cancelPurchaseOrder).mockResolvedValue(makeOrder({ status: 'CANCELLED' }) as never);
  vi.mocked(api.closeShortPurchaseOrder).mockResolvedValue(makeOrder({ status: 'RECEIVED' }) as never);
  vi.mocked(api.getRiskAssessments).mockResolvedValue(pageResponse([]));
  vi.mocked(api.getSettings).mockResolvedValue(null as never);
  vi.mocked(api.getLatestRefreshJob).mockResolvedValue(null);
});

afterEach(() => cleanup());

describe('Orders list filters, overdue badge, and pagination', () => {
  it('lists orders with supplier/facility/status and an Overdue badge', async () => {
    vi.mocked(api.getPurchaseOrders).mockResolvedValue(
      pageResponse([
        makeOrder({ id: 'po-over', reference_number: 'PO-OVER', overdue: true }),
        makeOrder({
          id: 'po-closed',
          reference_number: 'PO-CLOSED',
          status: 'RECEIVED',
          overdue: false,
          supplier_name: 'Mission for Essential Drugs',
        }),
      ]),
    );
    render(<OrdersPage />);

    const overdueRow = (await screen.findByText('PO-OVER')).closest('tr');
    expect(overdueRow).not.toBeNull();
    expect(within(overdueRow!).getByText('Overdue')).toBeInTheDocument();
    expect(within(overdueRow!).getByText('KEMSA')).toBeInTheDocument();
    expect(within(overdueRow!).getByText('Own Facility')).toBeInTheDocument();
    expect(within(overdueRow!).getByText('CONFIRMED')).toBeInTheDocument();
    const closedRow = screen.getByText('PO-CLOSED').closest('tr');
    expect(within(closedRow!).queryByText('Overdue')).not.toBeInTheDocument();
    expect(within(closedRow!).getByText('RECEIVED')).toBeInTheDocument();
  });

  it('sends status, supplier, facility, and overdue filters and paginates', async () => {
    vi.mocked(api.getPurchaseOrders).mockResolvedValue(
      pageResponse([makeOrder()], { total: 30, total_pages: 2 }),
    );
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');

    fireEvent.change(screen.getByLabelText('Status filter'), { target: { value: 'CONFIRMED' } });
    fireEvent.change(screen.getByLabelText('Supplier filter'), { target: { value: 'KEM' } });
    fireEvent.change(screen.getByLabelText('Facility filter'), { target: { value: 'fac-2' } });
    fireEvent.change(screen.getByLabelText('Overdue filter'), { target: { value: 'true' } });

    await waitFor(() => {
      const lastCall = vi.mocked(api.getPurchaseOrders).mock.calls.at(-1)?.[0];
      expect(lastCall).toEqual(
        expect.objectContaining({
          status: 'CONFIRMED',
          supplier_name: 'KEM',
          facility_id: 'fac-2',
          overdue: true,
          page: 1,
        }),
      );
    });

    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => {
      const lastCall = vi.mocked(api.getPurchaseOrders).mock.calls.at(-1)?.[0];
      expect(lastCall).toEqual(expect.objectContaining({ page: 2 }));
    });
  });

  it('shows API list errors', async () => {
    vi.mocked(api.getPurchaseOrders).mockRejectedValue(new Error('Orders unavailable'));
    render(<OrdersPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Orders unavailable');
  });
});

describe('New order', () => {
  it('shows the suggestion breakdown, suggests supplier names, and submits an edited quantity with expected date', async () => {
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');
    fireEvent.click(screen.getByRole('button', { name: /New order/i }));

    const dialog = await screen.findByRole('dialog', { name: 'New order' });
    fireEvent.change(within(dialog).getByLabelText('Order facility'), { target: { value: 'fac-1' } });
    fireEvent.change(within(dialog).getByLabelText('Order medicine'), { target: { value: 'med-1' } });

    expect(await within(dialog).findByText('Suggested quantity: 32 units')).toBeInTheDocument();
    expect(within(dialog).getByText(/Planning horizon/)).toHaveTextContent('19');
    expect(within(dialog).getByText(/Forecast demand/)).toBeInTheDocument();
    expect(within(dialog).getByText(/Demand over planning period/)).toBeInTheDocument();
    expect(within(dialog).getByText(/Safety stock/)).toHaveTextContent('20');
    expect(within(dialog).getByText(/Inventory on hand/)).toHaveTextContent('15');
    expect(within(dialog).getByText(/Open order remaining/)).toHaveTextContent('5');
    expect(within(dialog).getByText(/Incoming transfers/)).toHaveTextContent('10');
    expect(within(dialog).getByText(/Reserved transfers/)).toHaveTextContent('4');
    expect(within(dialog).getByText(/Average daily demand/)).toHaveTextContent('2.5');

    const quantityInput = within(dialog).getByLabelText('Quantity') as HTMLInputElement;
    expect(quantityInput.value).toBe('32');
    fireEvent.change(quantityInput, { target: { value: '40' } });

    const supplierOptions = Array.from(dialog.querySelectorAll('datalist option')).map(
      (option) => (option as HTMLOptionElement).value,
    );
    expect(supplierOptions).toContain('KEMSA');
    fireEvent.change(within(dialog).getByLabelText('Supplier'), { target: { value: 'KEMSA' } });
    fireEvent.change(within(dialog).getByLabelText('Expected delivery date'), {
      target: { value: '2027-02-01' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create order' }));

    await waitFor(() =>
      expect(api.createPurchaseOrder).toHaveBeenCalledWith(
        expect.objectContaining({
          facility_id: 'fac-1',
          medicine_id: 'med-1',
          supplier_name: 'KEMSA',
          quantity: 40,
          expected_delivery_date: '2027-02-01',
        }),
      ),
    );
  });

  it('shows the no-forecast API message and still allows a manual quantity', async () => {
    vi.mocked(api.getOrderSuggestion).mockRejectedValue(
      new Error('No usable forecast is available: latest completed forecast is stale'),
    );
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');
    fireEvent.click(screen.getByRole('button', { name: /New order/i }));
    const dialog = await screen.findByRole('dialog', { name: 'New order' });
    fireEvent.change(within(dialog).getByLabelText('Order facility'), { target: { value: 'fac-1' } });
    fireEvent.change(within(dialog).getByLabelText('Order medicine'), { target: { value: 'med-1' } });

    const alert = await within(dialog).findByRole('alert');
    expect(alert).toHaveTextContent(
      'No usable forecast is available: latest completed forecast is stale',
    );
    const quantityInput = within(dialog).getByLabelText('Quantity');
    expect(quantityInput).toBeEnabled();
    fireEvent.change(quantityInput, { target: { value: '12' } });
    fireEvent.change(within(dialog).getByLabelText('Supplier'), { target: { value: 'KEMSA' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create order' }));

    await waitFor(() =>
      expect(api.createPurchaseOrder).toHaveBeenCalledWith(
        expect.objectContaining({
          facility_id: 'fac-1',
          medicine_id: 'med-1',
          supplier_name: 'KEMSA',
          quantity: 12,
        }),
      ),
    );
  });

  it('keeps the modal open and shows API create errors', async () => {
    vi.mocked(api.createPurchaseOrder).mockRejectedValue(new Error('Reference already exists'));
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');
    fireEvent.click(screen.getByRole('button', { name: /New order/i }));
    const dialog = await screen.findByRole('dialog', { name: 'New order' });
    fireEvent.change(within(dialog).getByLabelText('Order facility'), { target: { value: 'fac-1' } });
    fireEvent.change(within(dialog).getByLabelText('Order medicine'), { target: { value: 'med-1' } });
    await within(dialog).findByText('Suggested quantity: 32 units');
    fireEvent.change(within(dialog).getByLabelText('Supplier'), { target: { value: 'KEMSA' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create order' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Reference already exists');
    expect(screen.getByRole('dialog', { name: 'New order' })).toBeInTheDocument();
  });
});

describe('Order detail actions and roles', () => {
  it('lets a manager cancel a confirmed order only after confirming', async () => {
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');
    fireEvent.click(screen.getByRole('button', { name: 'View order PO-AAA' }));

    await screen.findByRole('heading', { name: /Order PO-AAA/ });
    expect(screen.getByRole('button', { name: 'Receive stock' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Change date' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Close short' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Cancel order' }));
    const dialog = await screen.findByRole('dialog', { name: 'Confirm cancel order' });
    expect(api.cancelPurchaseOrder).not.toHaveBeenCalled();
    fireEvent.change(within(dialog).getByLabelText('Cancellation reason'), {
      target: { value: 'Changed plans' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm cancel' }));

    await waitFor(() => expect(api.cancelPurchaseOrder).toHaveBeenCalledWith('po-1', 'Changed plans'));
  });

  it('lets a manager change the date and confirm closing a partially received order short', async () => {
    const partial = makeOrder({
      status: 'PARTIALLY_RECEIVED',
      items: [
        {
          id: 'item-1',
          purchase_order_id: 'po-1',
          medicine_id: 'med-1',
          quantity_ordered: 10,
          quantity_received: 4,
          remaining_quantity: 6,
        },
      ],
      receipts: [
        {
          id: 'rec-1',
          purchase_order_id: 'po-1',
          purchase_order_item_id: 'item-1',
          quantity: 4,
          received_date: '2027-01-05',
          received_by: 'usr-manager',
          inventory_transaction_id: 'txn-1',
          client_request_key: 'key-1',
          created_at: '2027-01-05T10:00:00Z',
        },
      ],
    });
    vi.mocked(api.getPurchaseOrders).mockResolvedValue(pageResponse([partial]));
    vi.mocked(api.getPurchaseOrder).mockResolvedValue(partial);
    vi.mocked(api.changePurchaseOrderExpectedDate).mockResolvedValue({
      ...partial,
      expected_delivery_date: '2027-03-01',
    });
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');
    fireEvent.click(screen.getByRole('button', { name: 'View order PO-AAA' }));

    await screen.findByRole('heading', { name: /Order PO-AAA/ });
    expect(screen.queryByRole('button', { name: 'Cancel order' })).not.toBeInTheDocument();
    expect(screen.getByText('2027-01-05')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Change date' }));
    fireEvent.change(screen.getByLabelText('New expected date'), { target: { value: '2027-03-01' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save date' }));
    await waitFor(() =>
      expect(api.changePurchaseOrderExpectedDate).toHaveBeenCalledWith('po-1', '2027-03-01'),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Close short' }));
    const dialog = await screen.findByRole('dialog', { name: 'Confirm close short' });
    expect(api.closeShortPurchaseOrder).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm close short' }));
    await waitFor(() => expect(api.closeShortPurchaseOrder).toHaveBeenCalledWith('po-1'));
  });

  it('lets administrators create orders and manage confirmed orders', async () => {
    setUser(admin);
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');
    expect(screen.getByRole('button', { name: /New order/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'View order PO-AAA' }));
    await screen.findByRole('heading', { name: /Order PO-AAA/ });
    expect(screen.getByRole('button', { name: 'Receive stock' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Change date' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cancel order' })).toBeInTheDocument();
  });

  it('shows an officer only their facility orders and only the receive action', async () => {
    setUser(officer);
    vi.mocked(api.getPurchaseOrders).mockResolvedValue(
      pageResponse([
        makeOrder(),
        makeOrder({ id: 'po-other', facility_id: 'fac-2', reference_number: 'PO-OTHER' }),
      ]),
    );
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');

    await waitFor(() =>
      expect(api.getPurchaseOrders).toHaveBeenCalledWith(
        expect.objectContaining({ facility_id: 'fac-1' }),
      ),
    );
    const facilityFilter = screen.getByLabelText('Facility filter') as HTMLSelectElement;
    expect(Array.from(facilityFilter.options).map((option) => option.value)).toEqual(['fac-1']);
    expect(screen.queryByRole('button', { name: /New order/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'View order PO-AAA' }));
    await screen.findByRole('heading', { name: /Order PO-AAA/ });
    expect(screen.getByRole('button', { name: 'Receive stock' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Change date' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cancel order' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Close short' })).not.toBeInTheDocument();
  });

  it('shows an action API error without losing the detail view', async () => {
    vi.mocked(api.cancelPurchaseOrder).mockRejectedValue(
      new Error('Cannot cancel a purchase order after stock has been received'),
    );
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');
    fireEvent.click(screen.getByRole('button', { name: 'View order PO-AAA' }));
    await screen.findByRole('heading', { name: /Order PO-AAA/ });
    fireEvent.click(screen.getByRole('button', { name: 'Cancel order' }));
    const dialog = await screen.findByRole('dialog', { name: 'Confirm cancel order' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm cancel' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Cannot cancel a purchase order after stock has been received',
    );
    expect(screen.getByRole('heading', { name: /Order PO-AAA/ })).toBeInTheDocument();
  });
});

describe('Receive order idempotency and sending state', () => {
  it('creates the client key once when the form opens, disables while sending, and reuses the key on retry', async () => {
    let rejectFirst: ((error: Error) => void) | undefined;
    vi.mocked(api.receivePurchaseOrder)
      .mockImplementationOnce(
        () =>
          new Promise((_, reject) => {
            rejectFirst = reject;
          }),
      )
      .mockResolvedValueOnce(
        makeOrder({
          status: 'RECEIVED',
          items: [
            {
              id: 'item-1',
              purchase_order_id: 'po-1',
              medicine_id: 'med-1',
              quantity_ordered: 10,
              quantity_received: 10,
              remaining_quantity: 0,
            },
          ],
          receipts: [
            {
              id: 'rec-1',
              purchase_order_id: 'po-1',
              purchase_order_item_id: 'item-1',
              quantity: 10,
              received_date: '2027-01-06',
              received_by: 'usr-manager',
              inventory_transaction_id: 'txn-1',
              client_request_key: 'captured-later',
              created_at: '2027-01-06T10:00:00Z',
            },
          ],
        }) as never,
      );
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');
    fireEvent.click(screen.getByRole('button', { name: 'View order PO-AAA' }));
    await screen.findByRole('heading', { name: /Order PO-AAA/ });

    fireEvent.click(screen.getByRole('button', { name: 'Receive stock' }));
    const form = await screen.findByRole('form', { name: 'Receive stock form' });
    const expiry = new Date();
    expiry.setDate(expiry.getDate() + 30);
    fireEvent.change(within(form).getByLabelText('Batch number'), {
      target: { value: 'PO-LOT-TEST' },
    });
    fireEvent.change(within(form).getByLabelText('Expiry date'), {
      target: { value: inputDate(expiry) },
    });
    const submit = within(form).getByRole('button', { name: 'Record receipt' });
    fireEvent.click(submit);

    await waitFor(() => expect(api.receivePurchaseOrder).toHaveBeenCalledTimes(1));
    expect(submit).toBeDisabled();
    const firstPayload = vi.mocked(api.receivePurchaseOrder).mock.calls[0][1];
    expect(firstPayload.client_request_key).toBeTruthy();

    rejectFirst?.(new Error('Temporary failure'));
    expect(await within(form).findByRole('alert')).toHaveTextContent('Temporary failure');
    expect(submit).toBeEnabled();

    fireEvent.click(submit);
    await waitFor(() => expect(api.receivePurchaseOrder).toHaveBeenCalledTimes(2));
    const secondPayload = vi.mocked(api.receivePurchaseOrder).mock.calls[1][1];
    expect(secondPayload.client_request_key).toBe(firstPayload.client_request_key);
  });
});

describe('Supplier performance', () => {
  it('renders orders, fill rate, mean days, final delivery on time, and n/a values', async () => {
    vi.mocked(api.getSupplierPerformance).mockResolvedValue(
      pageResponse([
        {
          supplier_name: 'KEMSA',
          closed_order_count: 2,
          ordered_quantity: 100,
          received_quantity: 66,
          fill_rate: '0.6667',
          mean_days_to_final_receipt: '2.5000',
          completed_by_expected_date_share: '1.0000',
        },
        {
          supplier_name: 'Mission for Essential Drugs',
          closed_order_count: 0,
          ordered_quantity: 0,
          received_quantity: 0,
          fill_rate: 'n/a',
          mean_days_to_final_receipt: 'n/a',
          completed_by_expected_date_share: 'n/a',
        },
      ]),
    );
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');
    fireEvent.click(screen.getByRole('button', { name: 'Supplier performance' }));

    const kemsaRow = (await screen.findByText('KEMSA')).closest('tr');
    expect(kemsaRow).not.toBeNull();
    expect(screen.getByRole('columnheader', { name: 'Orders' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Fill rate' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Mean days' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Final delivery on time' })).toBeInTheDocument();
    expect(within(kemsaRow!).getByText('2')).toBeInTheDocument();
    expect(within(kemsaRow!).getByText('0.6667')).toBeInTheDocument();
    expect(within(kemsaRow!).getByText('2.5000')).toBeInTheDocument();
    expect(within(kemsaRow!).getByText('1.0000')).toBeInTheDocument();

    const naRow = screen.getByText('Mission for Essential Drugs').closest('tr');
    expect(within(naRow!).getAllByText('n/a')).toHaveLength(3);
  });

  it('scopes supplier performance to an officer facility', async () => {
    setUser(officer);
    render(<OrdersPage />);
    await screen.findByText('PO-AAA');
    fireEvent.click(screen.getByRole('button', { name: 'Supplier performance' }));
    await waitFor(() =>
      expect(api.getSupplierPerformance).toHaveBeenCalledWith(
        expect.objectContaining({ facility_id: 'fac-1' }),
      ),
    );
  });
});

describe('Stockout Risk create order pre-fill', () => {
  const riskItems = [
    {
      id: 'risk-order',
      facility_id: 'fac-1',
      medicine_id: 'med-1',
      forecast_run_id: 'run-1',
      assessed_at: '2027-01-01T00:00:00Z',
      risk_level: 'MEDIUM',
      currently_out_of_stock: false,
      days_to_breach: 12,
      projected_breach_date: '2027-01-13',
      projected_stockout_date: '2027-01-14',
      projected_shortage_units: 5,
      inventory_on_hand: 20,
      safety_stock: 30,
      reorder_point: 40,
      lead_time_days: 4,
      order_by_date: '2027-01-09',
      order_too_late: false,
    },
    {
      id: 'risk-none',
      facility_id: 'fac-1',
      medicine_id: 'med-2',
      forecast_run_id: 'run-1',
      assessed_at: '2027-01-01T00:00:00Z',
      risk_level: 'LOW',
      currently_out_of_stock: false,
      days_to_breach: null,
      projected_breach_date: null,
      projected_stockout_date: null,
      projected_shortage_units: 0,
      inventory_on_hand: 200,
      safety_stock: 30,
      reorder_point: 40,
      lead_time_days: null,
      order_by_date: null,
      order_too_late: null,
    },
  ];

  it('shows Create order only on rows with order timing for admin and manager and passes the pre-fill', async () => {
    setUser(manager);
    vi.mocked(api.getRiskAssessments).mockResolvedValue(pageResponse(riskItems));
    const onCreateOrder = vi.fn();
    render(<StockoutRiskPage onCreateOrder={onCreateOrder} />);

    const orderRow = (await screen.findByText(/Amoxicillin/)).closest('tr');
    const noneRow = screen.getByText('med-2').closest('tr');
    expect(orderRow).not.toBeNull();
    expect(within(orderRow!).getByRole('button', { name: 'Create order' })).toBeInTheDocument();
    expect(within(noneRow!).queryByRole('button', { name: 'Create order' })).not.toBeInTheDocument();

    fireEvent.click(within(orderRow!).getByRole('button', { name: 'Create order' }));
    expect(onCreateOrder).toHaveBeenCalledWith({
      facilityId: 'fac-1',
      medicineId: 'med-1',
    });
  });

  it('does not show Create order to an inventory officer', async () => {
    setUser(officer);
    vi.mocked(api.getRiskAssessments).mockResolvedValue(pageResponse(riskItems));
    render(<StockoutRiskPage />);
    await screen.findByText(/Amoxicillin/);
    expect(screen.queryByRole('button', { name: 'Create order' })).not.toBeInTheDocument();
  });

  it('opens New order pre-filled from the initial pre-fill and requests the suggestion', async () => {
    render(<OrdersPage initialPrefill={{ facilityId: 'fac-1', medicineId: 'med-1' }} />);

    const dialog = await screen.findByRole('dialog', { name: 'New order' });
    await waitFor(() =>
      expect(within(dialog).getByLabelText('Order facility')).toHaveValue('fac-1'),
    );
    expect(within(dialog).getByLabelText('Order medicine')).toHaveValue('med-1');
    await waitFor(() =>
      expect(api.getOrderSuggestion).toHaveBeenCalledWith('fac-1', 'med-1'),
    );
    expect(await within(dialog).findByText('Suggested quantity: 32 units')).toBeInTheDocument();
  });
});
