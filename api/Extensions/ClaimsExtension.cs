using System.Security.Claims;

namespace api.Extensions
{
    public static class ClaimsExtension
    {
        // Id, не ім'я: ім'я можна змінити, і старий токен тоді вказував би на іншого користувача.
        // OnTokenValidated (Program.cs) відхиляє токен без id, тож для автентифікованого запиту він є.
        public static string GetUserId(this ClaimsPrincipal user)
        {
            return user.FindFirstValue(ClaimTypes.NameIdentifier)!;
        }

        // Ключ кешу ролей/бану в OnTokenValidated; скидайте його, змінивши користувача.
        public static string AuthCacheKey(string userId) => $"auth_user_{userId}";
    }
}
