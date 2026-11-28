# Build context: demo/ (so the shared page template is available).
FROM mcr.microsoft.com/dotnet/sdk:9.0-alpine AS build
WORKDIR /src
COPY shop-dotnet/shop-dotnet.csproj ./
RUN dotnet restore
COPY shop-dotnet/Program.cs ./
RUN dotnet publish -c Release -o /out --no-restore

FROM mcr.microsoft.com/dotnet/aspnet:9.0-alpine
WORKDIR /app
COPY --from=build /out ./
COPY shared /app/shared
ENV PORT=3005 PAGE_TEMPLATE=/app/shared/page.html DOTNET_CLI_TELEMETRY_OPTOUT=1
USER 10001
EXPOSE 3005
ENTRYPOINT ["dotnet", "shop-dotnet.dll"]
