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

        var admins = await userManager.GetUsersInRoleAsync("Admin");

        // Знешкодження адміна, створеного старим сидером із публічно відомим паролем: без пароля й без ролі Admin
        foreach (var legacyAdmin in admins.ToList())
        {
            if (await userManager.CheckPasswordAsync(legacyAdmin, "Admin123!"))
            {
                await userManager.RemoveFromRoleAsync(legacyAdmin, "Admin");
                await userManager.RemovePasswordAsync(legacyAdmin);
                admins.Remove(legacyAdmin);
                Console.WriteLine($"Admin '{legacyAdmin.UserName}' had the old default password: removed its Admin role and password.");
            }
        }

        // Адміністратор створюється лише тоді, коли в БД ще немає жодного адміна
        if (admins.Count > 0)
        {
            return;
        }

        // Облікові дані беруться лише з конфігурації; без них адміна не створюємо
        var configuration = serviceProvider.GetRequiredService<IConfiguration>();
        var adminEmail = configuration["ADMIN_EMAIL"]?.Trim();
        var adminPassword = configuration["ADMIN_PASSWORD"];
        if (string.IsNullOrWhiteSpace(adminEmail) || string.IsNullOrWhiteSpace(adminPassword))
        {
            Console.WriteLine("No Admin user exists and ADMIN_EMAIL/ADMIN_PASSWORD are not set: skipping admin seeding.");
            return;
        }

        // Завжди новий обліковий запис: роль ніколи не видається наявному користувачу за email чи іменем.
        // Ім'я — частина email до '@', щоб сама адреса не показувалась як автор коментарів і списків.
        var user = new User
        {
            UserName = adminEmail.Split('@')[0],
            Email = adminEmail
        };

        var result = await userManager.CreateAsync(user, adminPassword);
        if (result.Succeeded)
        {
            result = await userManager.AddToRolesAsync(user, new[] { "User", "Admin" });
            if (!result.Succeeded)
            {
                // Без ролі Admin цей обліковий запис лише заблокував би повторну спробу на наступному старті
                await userManager.DeleteAsync(user);
            }
        }
        if (!result.Succeeded)
        {
            Console.WriteLine($"Admin seeding failed (set another ADMIN_EMAIL or free this name/email): {string.Join("; ", result.Errors.Select(e => e.Description))}");
            return;
        }

        Console.WriteLine($"Seeded Admin '{user.UserName}' from ADMIN_EMAIL.");
    }
}
