import axios from 'axios';

const API_BASE_URL = 'http://localhost:8000/api';

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Request interceptor: Add auth token to all requests
api.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('authToken');
    if (token) {
      config.headers.Authorization = `Token ${token}`;
    }
    return config;
  },
  (error) => {
    return Promise.reject(error);
  }
);

// Response interceptor: Handle 401 errors (redirect to login)
api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response && error.response.status === 401) {
      // Clear auth data
      localStorage.removeItem('authToken');
      localStorage.removeItem('authUser');

      // Redirect to login if not already there
      if (window.location.pathname !== '/login') {
        window.location.href = '/login';
      }
    }
    return Promise.reject(error);
  }
);

// Authentication API
export const authAPI = {
  register: (data) => api.post('/auth/register/', data),
  login: (data) => api.post('/auth/login/', data),
  logout: () => api.post('/auth/logout/'),
  getProfile: () => api.get('/auth/profile/'),
};

// Helper to build FormData from pet data with optional photo
export function buildPetFormData(data) {
  const formData = new FormData();
  Object.entries(data).forEach(([key, value]) => {
    if (value !== null && value !== undefined) {
      formData.append(key, value);
    }
  });
  return formData;
}

// Pet API
export const petAPI = {
  getAll: () => api.get('/pets/'),
  getOne: (id) => api.get(`/pets/${id}/`),
  create: (data) => api.post('/pets/', data, data instanceof FormData ? { headers: { 'Content-Type': 'multipart/form-data' } } : {}),
  update: (id, data) => api.put(`/pets/${id}/`, data, data instanceof FormData ? { headers: { 'Content-Type': 'multipart/form-data' } } : {}),
  delete: (id) => api.delete(`/pets/${id}/`),
};

// Weight Record API
export const weightAPI = {
  getAll: (petId = null) => {
    const url = petId ? `/weight-records/?pet=${petId}` : '/weight-records/';
    return api.get(url);
  },
  create: (data) => api.post('/weight-records/', data),
  update: (id, data) => api.put(`/weight-records/${id}/`, data),
  delete: (id) => api.delete(`/weight-records/${id}/`),
};

// Vaccination API
export const vaccinationAPI = {
  getAll: (petId = null) => {
    const url = petId ? `/vaccinations/?pet=${petId}` : '/vaccinations/';
    return api.get(url);
  },
  create: (data) => api.post('/vaccinations/', data),
  update: (id, data) => api.put(`/vaccinations/${id}/`, data),
  delete: (id) => api.delete(`/vaccinations/${id}/`),
};

// Vet Visit API
export const vetVisitAPI = {
  getAll: (petId = null) => {
    const url = petId ? `/vet-visits/?pet=${petId}` : '/vet-visits/';
    return api.get(url);
  },
  create: (data) => api.post('/vet-visits/', data),
  update: (id, data) => api.put(`/vet-visits/${id}/`, data),
  delete: (id) => api.delete(`/vet-visits/${id}/`),
};

export const sharingAPI = {
  getSharedWith: (petId) => api.get(`/pets/${petId}/shared-with/`),
  share: (petId, data) => api.post(`/pets/${petId}/share/`, data),
  unshare: (petId, shareId) => api.delete(`/pets/${petId}/share/${shareId}/`),
};

// Pet Assistant API (AI agent). Stateless: send the whole chat history every time,
// oldest first, ending with the new user message: [{ role: 'user'|'assistant', content }]
export const assistantAPI = {
  send: (messages) => api.post('/assistant/', { messages }),
};

export default api;