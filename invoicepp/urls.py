from django.urls import path
from . import views

urlpatterns = [
    path('', views.login_view, name='login'),               # home = login page
    path('logout/', views.logout_view, name='logout'),
    path('invoices/', views.index, name='index'),           # after login (?type=service for service)
    path('reports/', views.reports, name='reports'),        # reports page
    path('invoice/', views.add_invoice, name='add_invoice'),
    path('invoice/next-no/', views.next_no, name='next_invoice_no'),
    path('invoice/<str:invoiceid>/delete/', views.delete_invoice, name='delete_invoice'),
    path('invoice/<str:invoiceid>/edit/', views.edit_invoice, name='edit_invoice'),
    path('invoice/<str:invoiceid>/download/', views.download_invoice, name='download_invoice'),
    path('invoice/<str:invoiceid>/items/', views.invoice_items, name='invoice_items'),
    path('customer/add/', views.add_customer, name='add_customer'),
    path('customer/list/', views.customer_list, name='customer_url'),

    # user management (admins only)
    path('users/', views.users, name='users'),
    path('users/save/', views.save_user, name='save_user'),
    path('users/<int:uid>/delete/', views.delete_user, name='delete_user'),
]