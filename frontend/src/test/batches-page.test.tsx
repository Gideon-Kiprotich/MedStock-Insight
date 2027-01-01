import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { BatchesPage } from '../pages/BatchesPage';
import { Sidebar } from '../components/layout/Sidebar';
import { api } from '../api/client';
import { useAuth } from '../context/AuthContext';
import { inputDate } from '../utils/date';
import type { Batch, User } from '../types/api';

vi.mock('../api/client', () => ({
  api: {
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
    getBatches: vi.fn(),
    createTransaction: vi.fn(),
  },
}));

vi.mock('../context/AuthContext', () => ({ useAuth: vi.fn() }));

const baseUser = {
  id: 'usr-base',
  email: 'user@test.example',
  full_name: 'Test User',
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
};

const admin: User = {
  ...baseUser,
  id: 'usr-admin',
  role: { id: 'r-1', code: 'ADMINISTRATOR', name: 'Administrator' },
};

const manager: User = {
  ...baseUser,
  id: 'usr-manager',
  role: { id: 'r-2', code: 'SUPPLY_CHAIN_MANAGER', name: 'Supply Chain Manager' },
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
  {
    id: 'med-2',
    code: 'M2',
    generic_name: 'Paracetamol',
    strength: '500 mg',
    dosage_form: 'Tablet',
    unit_of_measure: 'tablets',
    is_active: true,
    created_at: '',
  },
];

const localToday = () => inputDate(new Date());
const localDay = (offset: number) => {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return inputDate(date);
};

function makeBatch(overrides: Partial<Batch> = {}): Batch {
  return {
    id: 'batch-1',
    facility_id: 'fac-1',
    medicine_id: 'med-1',
    batch_number: 'B-1',
    expiry_date: localDay(20),
    quantity: 10,
    expired: false,
    created_at: '2027-01-01T00:00:00Z',
    updated_at: '2027-01-01T00:00:00Z',
    ...overrides,
  };
}

function pageResponse(data: Batch[], overrides: Record<string, unknown> = {}) {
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
  cleanup();
  vi.resetAllMocks();
  setUser(admin);
  vi.mocked(api.getFacilities).mockResolvedValue(pageResponse(facilities as never));
  vi.mocked(api.getMedicines).mockResolvedValue(pageResponse(medicines as never));
  vi.mocked(api.getBatches).mockResolvedValue(
    pageResponse([
      makeBatch({
        id: 'batch-expired',
        batch_number: 'B-EXPIRED',
        expiry_date: localDay(-2),
        quantity: 15,
        expired: true,
      }),
      makeBatch({ id: 'batch-soon', batch_number: 'B-SOON', expiry_date: localDay(25), quantity: 20 }),
      makeBatch({ id: 'batch-valid', batch_number: 'B-VALID', expiry_date: localDay(150), quantity: 5 }),
    ]),
  );
  vi.mocked(api.createTransaction).mockResolvedValue({ id: 'tx-writeoff' } as never);
});

afterEach(() => cleanup());

describe('Batches page filters, badges, and pagination', () => {
  it('shows batch rows and expiry badges, and sends facility, medicine, and expiry filters', async () => {
    vi.mocked(api.getBatches).mockResolvedValue(
      pageResponse(
        [
          makeBatch({
            id: 'batch-expired',
            batch_number: 'B-EXPIRED',
            expiry_date: localDay(-2),
            quantity: 15,
            expired: true,
          }),
          makeBatch({ id: 'batch-soon', batch_number: 'B-SOON', expiry_date: localDay(25), quantity: 20 }),
          makeBatch({ id: 'batch-valid', batch_number: 'B-VALID', expiry_date: localDay(150), quantity: 5 }),
        ],
        { total: 30, total_pages: 2 },
      ),
    );
    render(<BatchesPage />);

    const expiredRow = (await screen.findByText('B-EXPIRED')).closest('tr');
    const soonRow = screen.getByText('B-SOON').closest('tr');
    const validRow = screen.getByText('B-VALID').closest('tr');
    expect(within(expiredRow!).getByText('Expired')).toBeInTheDocument();
    expect(within(soonRow!).getByText('Expiring soon')).toBeInTheDocument();
    expect(within(validRow!).getByText('Valid')).toBeInTheDocument();
    expect(within(expiredRow!).getByText('Own Facility')).toBeInTheDocument();
    expect(within(expiredRow!).getByText(/Amoxicillin/)).toBeInTheDocument();

    expect(api.getBatches).toHaveBeenCalledWith(
      expect.objectContaining({
        page: 1,
        page_size: 25,
        expired: false,
        expiring_within_days: 90,
      }),
    );

    fireEvent.change(screen.getByLabelText('Facility filter'), { target: { value: 'fac-2' } });
    fireEvent.change(screen.getByLabelText('Medicine filter'), { target: { value: 'med-2' } });
    fireEvent.change(screen.getByLabelText('Expiry filter'), { target: { value: '30' } });

    await waitFor(() => {
      const lastCall = vi.mocked(api.getBatches).mock.calls.at(-1)?.[0];
      expect(lastCall).toEqual(
        expect.objectContaining({
          facility_id: 'fac-2',
          medicine_id: 'med-2',
          expired: false,
          expiring_within_days: 30,
          page: 1,
        }),
      );
    });

    fireEvent.change(screen.getByLabelText('Expiry filter'), { target: { value: 'expired' } });
    await waitFor(() => {
      const lastCall = vi.mocked(api.getBatches).mock.calls.at(-1)?.[0];
      expect(lastCall).toEqual(
        expect.objectContaining({
          facility_id: 'fac-2',
          medicine_id: 'med-2',
          expired: true,
          page: 1,
        }),
      );
    });

    fireEvent.change(screen.getByLabelText('Expiry filter'), { target: { value: '60' } });
    await waitFor(() => {
      const lastCall = vi.mocked(api.getBatches).mock.calls.at(-1)?.[0];
      expect(lastCall).toEqual(
        expect.objectContaining({
          expired: false,
          expiring_within_days: 60,
          page: 1,
        }),
      );
    });

    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => {
      const lastCall = vi.mocked(api.getBatches).mock.calls.at(-1)?.[0];
      expect(lastCall).toEqual(expect.objectContaining({ page: 2 }));
    });
  });

  it('shows list errors', async () => {
    vi.mocked(api.getBatches).mockRejectedValue(new Error('Batches unavailable'));
    render(<BatchesPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Batches unavailable');
  });
});

describe('Batch write-off permissions and flow', () => {
  it('lets an administrator write off a batch after confirmation with quantity defaulting to all', async () => {
    render(<BatchesPage />);
    const row = (await screen.findByText('B-EXPIRED')).closest('tr');
    fireEvent.click(within(row!).getByRole('button', { name: 'Write off' }));

    const dialog = await screen.findByRole('dialog', { name: 'Write off batch' });
    const quantity = within(dialog).getByLabelText('Quantity') as HTMLInputElement;
    expect(quantity.value).toBe('15');
    fireEvent.change(within(dialog).getByLabelText(/Note/i), { target: { value: 'Damaged pack' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Review write-off' }));

    expect(api.createTransaction).not.toHaveBeenCalled();
    expect(within(dialog).getByText(/Confirm write-off/i)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm write-off' }));

    await waitFor(() =>
      expect(api.createTransaction).toHaveBeenCalledWith({
        facility_id: 'fac-1',
        medicine_id: 'med-1',
        transaction_type: 'ADJUSTMENT_OUT',
        quantity: 15,
        transaction_date: localToday(),
        batch_id: 'batch-expired',
        notes: 'Damaged pack',
      }),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('shows write-off errors inside the dialog and keeps it open for retry', async () => {
    vi.mocked(api.createTransaction).mockRejectedValue(new Error('Insufficient batch quantity'));
    render(<BatchesPage />);
    const row = (await screen.findByText('B-SOON')).closest('tr');
    fireEvent.click(within(row!).getByRole('button', { name: 'Write off' }));
    const dialog = await screen.findByRole('dialog', { name: 'Write off batch' });
    fireEvent.change(within(dialog).getByLabelText('Quantity'), { target: { value: '17' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Review write-off' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm write-off' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Insufficient batch quantity');
    expect(screen.getByRole('dialog', { name: 'Write off batch' })).toBeInTheDocument();
  });

  it('hides write-off from managers and limits officers to their own facility rows', async () => {
    setUser(manager);
    render(<BatchesPage />);
    await screen.findByText('B-EXPIRED');
    expect(screen.queryByRole('button', { name: 'Write off' })).not.toBeInTheDocument();
    cleanup();

    setUser(officer);
    vi.mocked(api.getBatches).mockResolvedValue(
      pageResponse([
        makeBatch({
          id: 'batch-own',
          batch_number: 'B-OWN',
          facility_id: 'fac-1',
          expiry_date: localDay(-1),
          quantity: 8,
          expired: true,
        }),
        makeBatch({
          id: 'batch-other',
          batch_number: 'B-OTHER',
          facility_id: 'fac-2',
          expiry_date: localDay(20),
          quantity: 6,
        }),
      ]),
    );
    render(<BatchesPage />);
    await screen.findByText('B-OWN');

    await waitFor(() =>
      expect(api.getBatches).toHaveBeenCalledWith(
        expect.objectContaining({ facility_id: 'fac-1', page: 1 }),
      ),
    );
    const facilityFilter = screen.getByLabelText('Facility filter') as HTMLSelectElement;
    expect(Array.from(facilityFilter.options).map((option) => option.value)).toEqual(['fac-1']);
    const ownRow = screen.getByText('B-OWN').closest('tr');
    const otherRow = screen.getByText('B-OTHER').closest('tr');
    expect(within(ownRow!).getByRole('button', { name: 'Write off' })).toBeInTheDocument();
    expect(within(otherRow!).queryByRole('button', { name: 'Write off' })).not.toBeInTheDocument();
  });
});

describe('Batches navigation', () => {
  it('adds a Batches item to the sidebar', () => {
    setUser(admin);
    const onTabChange = vi.fn();
    render(<Sidebar currentTab="dashboard" onTabChange={onTabChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Batches' }));
    expect(onTabChange).toHaveBeenCalledWith('batches');
  });
});
