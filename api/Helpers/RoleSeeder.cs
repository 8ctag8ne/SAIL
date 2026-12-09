using api.Models.DTOs.Account;
using api.Models.Entities;
using api.Services.Interfaces;
using Microsoft.AspNetCore.Identity;


public static class RoleHelper
{
    public static async Task SeedRolesAndAdmin(IServiceProvider serviceProvider, ITokenService tokenService)
    {
        var roleManager = serviceProvider.GetRequiredService<RoleManager<IdentityRole>>();

        // Визначення системних ролей із фіксованими ідентифікаторами для нової інфраструктури
        var roleDefinitions = new (string Name, string Id)[]
        {
            ("Admin", "28ce31cc-ab42-49c6-98d6-d74ddfb3b012"),
            ("Librarian", "a96399e8-3c1f-4626-9da2-bf3550a09c34"),
            ("User", "ea9624f7-b305-40a5-885e-d93786cc4620")
        };

        foreach (var (roleName, roleId) in roleDefinitions)
        {
            // Якщо роль уже існує в БД — не чіпаємо її; якщо немає — створюємо
            if (!await roleManager.RoleExistsAsync(roleName))
            {
                await roleManager.CreateAsync(new IdentityRole
                {
                    Id = roleId,
                    Name = roleName,
                    NormalizedName = roleName.ToUpperInvariant()
                });
            }
        }

        var userManager = serviceProvider.GetRequiredService<UserManager<User>>();

        // Адміністратор створюється лише тоді, коли в БД ще немає жодного адміна
        if ((await userManager.GetUsersInRoleAsync("Admin")).Count > 0)
        {
            return;
        }

        // Облікові дані беруться лише з конфігурації; без них адміна не створюємо
        var configuration = serviceProvider.GetRequiredService<IConfiguration>();
        var adminEmail = configuration["ADMIN_EMAIL"];
        var adminPassword = configuration["ADMIN_PASSWORD"];
        if (string.IsNullOrWhiteSpace(adminEmail) || string.IsNullOrWhiteSpace(adminPassword))
        {
            Console.WriteLine("No Admin user exists and ADMIN_EMAIL/ADMIN_PASSWORD are not set: skipping admin seeding.");
            return;
        }

        // Завжди новий обліковий запис: роль ніколи не видається наявному користувачу за email чи іменем
        var user = new User
        {
            UserName = adminEmail,
            Email = adminEmail
        };

        var result = await userManager.CreateAsync(user, adminPassword);
        if (!result.Succeeded)
        {
            Console.WriteLine($"Admin seeding failed: {string.Join("; ", result.Errors.Select(e => e.Description))}");
            return;
        }

        await userManager.AddToRoleAsync(user, "User");
        await userManager.AddToRoleAsync(user, "Admin");
    }
}
