import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { InventoryPage } from '../pages/InventoryPage';
import { api } from '../api/client';
import { useAuth } from '../context/AuthContext';

vi.mock('../api/client', () => ({
  api: {
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
    getInventoryBalances: vi.fn(),
    getInventoryTransactions: vi.fn(),
    createTransaction: vi.fn(),
  },
}));

vi.mock('../context/AuthContext', () => ({ useAuth: vi.fn() }));

const admin = {
  id: 'usr-admin',
  email: 'admin@test.example',
  full_name: 'Test Administrator',
  role: { id: 'r-1', code: 'ADMINISTRATOR' as const, name: 'Administrator' },
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
};

const facilities = {
  data: [{ id: 'fac-1', code: 'F1', name: 'Test Facility', is_active: true, created_at: '' }],
  pagination: { page: 1, page_size: 50, total: 1, total_pages: 1 },
};

const medicines = {
  data: [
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
  ],
  pagination: { page: 1, page_size: 200, total: 1, total_pages: 1 },
};

const emptyBalances = {
  data: [],
  pagination: { page: 1, page_size: 200, total: 0, total_pages: 0 },
};

const emptyTransactions = {
  data: [],
  pagination: { page: 1, page_size: 25, total: 0, total_pages: 0 },
};

const localToday = () => {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${now.getFullYear()}-${month}-${day}`;
};

const localFutureDay = (days: number) => {
  const future = new Date();
  future.setDate(future.getDate() + days);
  const month = String(future.getMonth() + 1).padStart(2, '0');
  const day = String(future.getDate()).padStart(2, '0');
  return `${future.getFullYear()}-${month}-${day}`;
};

const openForm = async () => {
  render(<InventoryPage />);
  await waitFor(() => expect(api.getFacilities).toHaveBeenCalled());
  await screen.findByRole('option', { name: 'Test Facility' });
  fireEvent.click(screen.getByRole('button', { name: /Record Inventory Transaction/i }));
  const form = screen.getByRole('form', { name: 'Record inventory transaction form' });
  await within(form).findByRole('option', { name: 'Test Facility (F1)' });
  fireEvent.change(within(form).getByLabelText('Facility'), { target: { value: 'fac-1' } });
  fireEvent.change(within(form).getByLabelText('Medicine'), { target: { value: 'med-1' } });
  fireEvent.change(within(form).getByLabelText('Quantity'), { target: { value: '5' } });
  fireEvent.change(within(form).getByLabelText('Batch Number'), { target: { value: 'LOT-TEST' } });
  fireEvent.change(within(form).getByLabelText('Expiry Date'), {
    target: { value: localFutureDay(30) },
  });
  return form;
};

beforeEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.mocked(useAuth).mockReturnValue({ user: admin } as never);
  vi.mocked(api.getFacilities).mockResolvedValue(facilities as never);
  vi.mocked(api.getMedicines).mockResolvedValue(medicines as never);
  vi.mocked(api.getInventoryBalances).mockResolvedValue(emptyBalances as never);
  vi.mocked(api.getInventoryTransactions).mockResolvedValue(emptyTransactions as never);
  vi.mocked(api.createTransaction).mockResolvedValue({ id: 'tx-new' } as never);
});

afterEach(() => cleanup());

describe('Inventory transaction form', () => {
  it("sends today's local date as transaction_date", async () => {
    const form = await openForm();

    fireEvent.click(within(form).getByRole('button', { name: 'Record Transaction' }));

    await waitFor(() =>
      expect(api.createTransaction).toHaveBeenCalledWith(
        expect.objectContaining({
          facility_id: 'fac-1',
          medicine_id: 'med-1',
          quantity: 5,
          transaction_date: localToday(),
        }),
      ),
    );
  });

  it('sends a changed transaction date', async () => {
    const form = await openForm();

    fireEvent.change(within(form).getByLabelText('Transaction Date'), {
      target: { value: '2026-01-15' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Record Transaction' }));

    await waitFor(() =>
      expect(api.createTransaction).toHaveBeenCalledWith(
        expect.objectContaining({ transaction_date: '2026-01-15' }),
      ),
    );
  });

  it('shows a rejected transaction error inside the form and keeps the dialog open', async () => {
    vi.mocked(api.createTransaction).mockRejectedValue(
      new Error('Transaction would make inventory negative'),
    );
    const form = await openForm();

    fireEvent.click(within(form).getByRole('button', { name: 'Record Transaction' }));

    expect(await within(form).findByRole('alert')).toHaveTextContent(
      'Transaction would make inventory negative',
    );
    expect(
      screen.getByRole('form', { name: 'Record inventory transaction form' }),
    ).toBeInTheDocument();
  });
});
