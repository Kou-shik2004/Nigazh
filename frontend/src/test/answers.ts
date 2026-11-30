// Answers of the real API, copied from it, for tests that need a page to load (frontend design 10, E16: MSW answers are
// copies of real ones, never invented shapes).

// `GET /api/v1/me` for a Buyer.
export const meAnswer = {
  id: '3f9d3c1a-6c1f-4b7e-9a51-2f2b7d1c0a11',
  email: 'asha@example.com',
  name: 'Asha',
  role: 'buyer',
  status: 'active',
  organizerProfileStatus: null,
  createdAt: '2026-11-20T09:00:00Z',
  updatedAt: '2026-11-20T09:00:00Z',
}

// `GET /api/v1/shows`: a numbered page of the Shows still ahead (low-level 2). The first Show starts at 20:30 UTC on 5 Dec,
// which is 2:00 am on 6 Dec in India: the Indian date is not the UTC date.
export const showsAnswer = {
  data: [
    {
      id: '0b1c8f0e-5a4d-4c55-9a3e-6a2a0e8f7c01',
      name: 'Midnight Ragas',
      performer: 'Arijit Singh',
      venue: {
        id: '8d2f5d52-1b0c-4a3e-8c47-0f6b1e3a9d10',
        name: 'Jio World Garden',
        city: 'Mumbai',
      },
      startsAt: '2026-12-05T20:30:00Z',
      bookingOpensAt: '2026-11-25T04:30:00Z',
      posterUrl: null,
      fromPrice: '499.00',
    },
    {
      id: '6e9d3a14-7c22-4f1b-b8a0-3d5c9e7a2b02',
      name: 'Monsoon Sessions',
      performer: 'Prateek Kuhad',
      venue: {
        id: '2a7c4b90-3e11-4d68-a5f2-9b0d6c1e8f20',
        name: 'Phoenix Marketcity',
        city: 'Pune',
      },
      startsAt: '2026-12-20T13:30:00Z',
      bookingOpensAt: '2026-12-01T04:30:00Z',
      posterUrl: null,
      fromPrice: '499.00',
    },
  ],
  page: 1,
  limit: 20,
  total: 2,
  totalPages: 1,
}

export const noShowsAnswer = { data: [], page: 1, limit: 20, total: 0, totalPages: 0 }

// `GET /api/v1/venues?pageSize=100`: two Venues share a city.
export const venuesAnswer = {
  data: [
    { id: '8d2f5d52-1b0c-4a3e-8c47-0f6b1e3a9d10', name: 'Jio World Garden', city: 'Mumbai' },
    { id: '2a7c4b90-3e11-4d68-a5f2-9b0d6c1e8f20', name: 'Phoenix Marketcity', city: 'Pune' },
    { id: '5c1e7a44-9d02-4b8e-a3f6-1e4d8b2c6a31', name: 'NSCI Dome', city: 'Mumbai' },
  ],
  page: 1,
  limit: 100,
  total: 3,
  totalPages: 1,
}

// `GET /api/v1/shows/{showId}`: booking opens at 10:00 on 25 Nov in India.
export const showAnswer = {
  id: '0b1c8f0e-5a4d-4c55-9a3e-6a2a0e8f7c01',
  name: 'Midnight Ragas',
  performer: 'Arijit Singh',
  description: 'An evening of ragas.',
  venue: { id: '8d2f5d52-1b0c-4a3e-8c47-0f6b1e3a9d10', name: 'Jio World Garden', city: 'Mumbai' },
  startsAt: '2026-12-05T20:30:00Z',
  bookingOpensAt: '2026-11-25T04:30:00Z',
  bookingClosesAt: '2026-12-05T20:30:00Z',
  refundDeadline: '2026-12-01T00:00:00Z',
  ticketLimit: 4,
  queueEnabled: false,
  status: 'published',
  blocks: [
    {
      id: '11111111-1111-4111-8111-111111111111',
      name: 'Gold',
      rowCount: 5,
      seatsPerRow: 20,
      price: '2500.00',
    },
    {
      id: '22222222-2222-4222-8222-222222222222',
      name: 'Silver',
      rowCount: 10,
      seatsPerRow: 30,
      price: '999.50',
    },
  ],
  poster: null,
}
